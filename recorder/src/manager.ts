/**
 * Owns all active recordings (at most one per Discord server) and the rules
 * around starting and stopping them. Both the slash commands and the local
 * control API (used by the web UI) go through this class.
 */
import { readFileSync, readdirSync, statSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import type { Client, Guild, GuildMember, VoiceBasedChannel } from "discord.js";
import type { Campaign, CampaignDirectory } from "./campaigns.js";
import type { Config } from "./config.js";
import type { ConsentStore } from "./consent.js";
import { logger } from "./logger.js";
import { RecordingSession, makeSessionId, type SessionInfo } from "./session.js";

/** An error whose message is safe and useful to show to the DM as-is. */
export class UserFacingError extends Error {}

export interface StartRequest {
  guild: Guild;
  voiceChannel?: VoiceBasedChannel;
  campaignSlug?: string;
  startedBy: GuildMember | { id: string; displayName: string };
  textChannelId?: string | null;
}

export interface Announcer {
  started(session: RecordingSession): Promise<void>;
  stopped(session: RecordingSession, info: SessionInfo): Promise<void>;
  joinedWithoutConsent(session: RecordingSession, member: GuildMember): Promise<void>;
}

export class RecordingManager {
  private readonly sessions = new Map<string, RecordingSession>();
  announcer: Announcer | undefined;

  constructor(
    private readonly client: Client,
    private readonly config: Config,
    readonly campaigns: CampaignDirectory,
    readonly consent: ConsentStore,
  ) {}

  get sessionsDir(): string {
    return join(this.config.dataDir, "sessions");
  }

  active(guildId: string): RecordingSession | undefined {
    return this.sessions.get(guildId);
  }

  all(): RecordingSession[] {
    return [...this.sessions.values()];
  }

  async start(req: StartRequest): Promise<RecordingSession> {
    const { guild } = req;
    if (this.sessions.has(guild.id)) {
      throw new UserFacingError("I'm already recording on this server. Use /scribe stop first.");
    }

    const campaign = this.resolveCampaign(guild.id, req.campaignSlug, req.voiceChannel?.id);
    const voiceChannel = req.voiceChannel ?? (await this.findVoiceChannel(guild, campaign, req.startedBy.id));

    // Starting a recording counts as the DM's own consent.
    this.consent.set(guild.id, req.startedBy.id, true);

    const id = makeSessionId(this.sessionsDir, campaign.slug);
    const session = new RecordingSession({
      id,
      dir: join(this.sessionsDir, id),
      guild,
      voiceChannel,
      campaign,
      textChannelId: req.textChannelId ?? campaign.discord.text_channel_id ?? null,
      startedBy: req.startedBy.id,
      consent: this.consent,
      silenceEndMs: this.config.SILENCE_END_MS,
      onFatalDisconnect: (s) => void this.finish(s),
    });
    this.sessions.set(guild.id, session);
    try {
      await session.start();
    } catch (err) {
      this.sessions.delete(guild.id);
      throw new UserFacingError((err as Error).message);
    }
    await this.announcer?.started(session).catch((err) => logger.warn({ err: String(err) }, "Start announcement failed"));
    return session;
  }

  async stop(guildId: string): Promise<SessionInfo> {
    const session = this.sessions.get(guildId);
    if (!session) throw new UserFacingError("I'm not recording on this server right now.");
    await session.stop();
    return this.finish(session);
  }

  /** Stop every recording, e.g. on shutdown. Files are flushed before returning. */
  async stopAll(): Promise<void> {
    await Promise.all(this.all().map((s) => this.stop(s.guildId).catch(() => undefined)));
  }

  async setConsent(guildId: string, userId: string, optedIn: boolean): Promise<void> {
    this.consent.set(guildId, userId, optedIn);
    const session = this.sessions.get(guildId);
    if (!session) return;
    if (optedIn) session.refreshConsent(userId);
    else await session.optOut(userId);
  }

  /** Called on voice state changes so late arrivals are classified (and told about opt-in). */
  async onMemberJoined(member: GuildMember, channelId: string): Promise<void> {
    const session = this.sessions.get(member.guild.id);
    if (!session || session.voiceChannel.id !== channelId || member.user.bot) return;
    const reason = session.classify(member.id);
    if (reason === "not_opted_in") await this.announcer?.joinedWithoutConsent(session, member).catch(() => undefined);
  }

  private async finish(session: RecordingSession): Promise<SessionInfo> {
    this.sessions.delete(session.guildId);
    const info = session.info;
    await this.announcer?.stopped(session, info).catch((err) => logger.warn({ err: String(err) }, "Stop announcement failed"));
    await this.notifyScribe(info.id);
    return info;
  }

  /** Tell the Python side a session is ready to process. Failure is not fatal:
   * Scribe also picks up unprocessed sessions when it starts. */
  private async notifyScribe(sessionId: string): Promise<void> {
    try {
      const res = await fetch(`${this.config.SCRIBE_URL}/api/sessions/${encodeURIComponent(sessionId)}/recorded`, {
        method: "POST",
        headers: this.config.INTERNAL_API_TOKEN ? { authorization: `Bearer ${this.config.INTERNAL_API_TOKEN}` } : {},
        signal: AbortSignal.timeout(5_000),
      });
      if (!res.ok) logger.warn({ status: res.status, sessionId }, "Scribe did not accept the session notification");
    } catch (err) {
      logger.warn({ err: String(err), sessionId }, "Could not reach Scribe; it will pick the session up when it starts");
    }
  }

  resolveCampaign(guildId: string, slug?: string, voiceChannelId?: string): Campaign {
    if (slug) {
      const campaign = this.campaigns.get(slug);
      if (!campaign) throw new UserFacingError(`I can't find a campaign called "${slug}". Create it in the Scribe web UI first.`);
      if (campaign.discord.guild_id && campaign.discord.guild_id !== guildId) {
        throw new UserFacingError(`"${campaign.name}" belongs to a different Discord server.`);
      }
      return campaign;
    }
    const picked = this.campaigns.pickDefault(guildId, voiceChannelId);
    if (picked) return picked;
    const options = this.campaigns.forGuild(guildId);
    throw new UserFacingError(
      options.length === 0
        ? "There are no campaigns set up yet. Open the Scribe web UI (http://localhost:8000) and create one."
        : `Which campaign is this? Use /scribe start campaign:<name>. Options: ${options.map((c) => c.name).join(", ")}`,
    );
  }

  private async findVoiceChannel(guild: Guild, campaign: Campaign, userId: string): Promise<VoiceBasedChannel> {
    // 1) The channel the person who started the recording is sitting in.
    const member = await guild.members.fetch(userId).catch(() => undefined);
    if (member?.voice.channel) return member.voice.channel;
    // 2) The campaign's default voice channel.
    const id = campaign.discord.voice_channel_id;
    if (id) {
      const channel = await guild.channels.fetch(id).catch(() => null);
      if (channel?.isVoiceBased()) return channel;
    }
    // 3) The DM's channel (useful when starting from the web UI).
    if (campaign.dm.discord_id) {
      const dm = await guild.members.fetch(campaign.dm.discord_id).catch(() => undefined);
      if (dm?.voice.channel) return dm.voice.channel;
    }
    throw new UserFacingError("Join a voice channel first (or set a default voice channel in the campaign), then start again.");
  }

  /**
   * After a crash or power cut, sessions can be left in the "recording" state.
   * Mark them as recorded (flagged as interrupted) so they can still be processed.
   */
  recoverInterruptedSessions(): string[] {
    const recovered: string[] = [];
    let entries: string[] = [];
    try {
      entries = readdirSync(this.sessionsDir);
    } catch {
      return recovered;
    }
    for (const id of entries) {
      const path = join(this.sessionsDir, id, "session.json");
      try {
        const info = JSON.parse(readFileSync(path, "utf8")) as SessionInfo;
        if (info.state !== "recording") continue;
        info.state = "recorded";
        info.interrupted = true;
        info.ended_at = new Date(latestMtime(join(this.sessionsDir, id)) ?? statSync(path).mtimeMs).toISOString();
        writeFileSync(path, JSON.stringify(info, null, 2));
        recovered.push(id);
      } catch {
        /* not a session folder */
      }
    }
    if (recovered.length) logger.warn({ recovered }, "Recovered sessions left open by an earlier crash");
    return recovered;
  }

  get discordClient(): Client {
    return this.client;
  }
}

/** Newest modification time of any audio file in a session: the best guess for when it ended. */
function latestMtime(sessionDir: string): number | undefined {
  let latest: number | undefined;
  try {
    for (const user of readdirSync(join(sessionDir, "audio"))) {
      for (const file of readdirSync(join(sessionDir, "audio", user))) {
        const m = statSync(join(sessionDir, "audio", user, file)).mtimeMs;
        if (latest === undefined || m > latest) latest = m;
      }
    }
  } catch {
    /* no audio yet */
  }
  return latest;
}
