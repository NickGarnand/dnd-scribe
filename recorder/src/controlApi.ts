/**
 * Small local HTTP API so the Scribe web UI can start/stop recordings with a
 * button instead of a slash command.
 *
 *   GET  /health                       -> { ok, discord: "ready" | "connecting" }
 *   GET  /status                       -> { recordings: [...] }
 *   GET  /guilds                       -> servers the bot is in (for the UI)
 *   POST /recordings/start  { guildId, campaign?, voiceChannelId? }
 *   POST /recordings/stop   { guildId }
 *
 * It listens on 127.0.0.1 by default (only this PC can reach it). When
 * INTERNAL_API_TOKEN is set, every request except /health must carry it as a
 * Bearer token, which matters once the services run on a network (Docker/cloud).
 */
import { timingSafeEqual } from "node:crypto";
import { createServer, type IncomingMessage, type Server, type ServerResponse } from "node:http";
import type { Config } from "./config.js";
import { logger } from "./logger.js";
import { UserFacingError, type RecordingManager } from "./manager.js";

const MAX_BODY_BYTES = 16 * 1024;

function send(res: ServerResponse, status: number, body: unknown): void {
  res.writeHead(status, { "content-type": "application/json" });
  res.end(JSON.stringify(body));
}

async function readJson(req: IncomingMessage): Promise<Record<string, unknown>> {
  let size = 0;
  const chunks: Buffer[] = [];
  for await (const chunk of req) {
    size += (chunk as Buffer).length;
    if (size > MAX_BODY_BYTES) throw new UserFacingError("Request too large.");
    chunks.push(chunk as Buffer);
  }
  if (!chunks.length) return {};
  try {
    return JSON.parse(Buffer.concat(chunks).toString("utf8")) as Record<string, unknown>;
  } catch {
    throw new UserFacingError("Request body is not valid JSON.");
  }
}

function authorized(req: IncomingMessage, token: string | undefined): boolean {
  if (!token) return true;
  const given = Buffer.from(req.headers.authorization?.replace(/^Bearer\s+/i, "") ?? "");
  const expected = Buffer.from(token);
  return given.length === expected.length && timingSafeEqual(given, expected);
}

export function startControlApi(config: Config, manager: RecordingManager): Server {
  const client = manager.discordClient;

  const server = createServer(async (req, res) => {
    const url = new URL(req.url ?? "/", "http://localhost");
    try {
      if (req.method === "GET" && url.pathname === "/health") {
        return send(res, 200, { ok: true, discord: client.isReady() ? "ready" : "connecting" });
      }
      if (!authorized(req, config.INTERNAL_API_TOKEN)) return send(res, 401, { error: "Unauthorized" });

      if (req.method === "GET" && url.pathname === "/status") {
        return send(res, 200, { recordings: manager.all().map((s) => s.summary()) });
      }
      if (req.method === "GET" && url.pathname === "/guilds") {
        return send(res, 200, {
          guilds: client.guilds.cache.map((g) => ({
            id: g.id,
            name: g.name,
            voiceChannels: g.channels.cache.filter((c) => c.isVoiceBased()).map((c) => ({ id: c.id, name: c.name })),
            // People currently in voice (known without the privileged members intent),
            // so the campaign editor can add players with one click.
            voiceMembers: g.voiceStates.cache
              .filter((v) => v.channelId && v.member && !v.member.user.bot)
              .map((v) => ({ id: v.id, name: v.member!.displayName })),
          })),
        });
      }
      if (req.method === "POST" && url.pathname === "/recordings/start") {
        const body = await readJson(req);
        const guild = client.guilds.cache.get(String(body.guildId ?? ""));
        if (!guild) throw new UserFacingError("The bot isn't in that Discord server. Invite it first (see the Setup page).");
        let voiceChannel;
        if (body.voiceChannelId) {
          const ch = await guild.channels.fetch(String(body.voiceChannelId)).catch(() => null);
          if (!ch?.isVoiceBased()) throw new UserFacingError("That voice channel doesn't exist anymore.");
          voiceChannel = ch;
        }
        const campaign = manager.resolveCampaign(guild.id, body.campaign ? String(body.campaign) : undefined, voiceChannel?.id);
        // From the UI, the DM is the person acting.
        const starter = campaign.dm.discord_id
          ? { id: campaign.dm.discord_id, displayName: campaign.dm.name ?? "DM" }
          : { id: client.user!.id, displayName: "Scribe app" };
        const session = await manager.start({ guild, voiceChannel, campaignSlug: campaign.slug, startedBy: starter });
        return send(res, 200, { recording: session.summary() });
      }
      if (req.method === "POST" && url.pathname === "/recordings/stop") {
        const body = await readJson(req);
        const info = await manager.stop(String(body.guildId ?? ""));
        return send(res, 200, { session: info });
      }
      return send(res, 404, { error: "Not found" });
    } catch (err) {
      if (err instanceof UserFacingError) return send(res, 400, { error: err.message });
      logger.error({ err }, "Control API request failed");
      return send(res, 500, { error: "The recorder hit an unexpected error. Check its log for details." });
    }
  });

  server.on("error", (err: NodeJS.ErrnoException) => {
    if (err.code === "EADDRINUSE") {
      logger.error(`Port ${config.RECORDER_PORT} is already in use. Is the recorder already running? Change RECORDER_PORT in .env if needed.`);
    } else logger.error({ err }, "Control API server error");
  });
  server.listen(config.RECORDER_PORT, config.RECORDER_HOST, () =>
    logger.info(`Control API listening on http://${config.RECORDER_HOST}:${config.RECORDER_PORT}`),
  );
  return server;
}
