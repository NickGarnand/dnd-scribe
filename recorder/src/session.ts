/**
 * One recording session: the bot sitting in a voice channel and writing every
 * opted-in participant to their own track.
 */
import { existsSync, mkdirSync, renameSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import {
  VoiceConnectionStatus,
  entersState,
  joinVoiceChannel,
  type VoiceConnection,
} from "@discordjs/voice";
import type { Guild, VoiceBasedChannel } from "discord.js";
import type { Campaign } from "./campaigns.js";
import type { ConsentStore } from "./consent.js";
import { logger } from "./logger.js";
import { UserTrack } from "./track.js";

export type SkipReason = "not_opted_in" | "excluded" | "bot" | "opted_out";

/** Mirrors SessionInfo in scribe/src/scribe/sessions.py. */
export interface SessionInfo {
  id: string;
  campaign: string;
  guild_id: string;
  voice_channel_id: string;
  text_channel_id: string | null;
  started_at: string;
  ended_at: string | null;
  state: "recording" | "recorded" | "failed";
  participants: Record<string, { display_name: string; username: string | null }>;
  skipped: Record<string, SkipReason>;
  started_by: string;
  interrupted?: boolean;
}

export interface SessionOptions {
  id: string;
  dir: string;
  guild: Guild;
  voiceChannel: VoiceBasedChannel;
  campaign: Campaign;
  textChannelId: string | null;
  startedBy: string;
  consent: ConsentStore;
  silenceEndMs: number;
  /** Called when the connection is lost for good, so the manager can clean up. */
  onFatalDisconnect: (session: RecordingSession) => void;
}

const CONNECT_TIMEOUT_MS = 30_000;

export class RecordingSession {
  readonly info: SessionInfo;
  readonly startedAtMs = Date.now();
  private connection: VoiceConnection | undefined;
  private readonly tracks = new Map<string, UserTrack>();
  private stopping = false;

  constructor(private readonly opts: SessionOptions) {
    this.info = {
      id: opts.id,
      campaign: opts.campaign.slug,
      guild_id: opts.guild.id,
      voice_channel_id: opts.voiceChannel.id,
      text_channel_id: opts.textChannelId,
      started_at: new Date(this.startedAtMs).toISOString(),
      ended_at: null,
      state: "recording",
      participants: {},
      skipped: {},
      started_by: opts.startedBy,
    };
  }

  get id(): string {
    return this.info.id;
  }
  get guildId(): string {
    return this.opts.guild.id;
  }
  get voiceChannel(): VoiceBasedChannel {
    return this.opts.voiceChannel;
  }
  get campaign(): Campaign {
    return this.opts.campaign;
  }

  /** Join the voice channel and start listening. Throws a friendly error on failure. */
  async start(): Promise<void> {
    mkdirSync(join(this.opts.dir, "audio"), { recursive: true });
    this.saveInfo();

    const connection = joinVoiceChannel({
      channelId: this.opts.voiceChannel.id,
      guildId: this.opts.guild.id,
      adapterCreator: this.opts.guild.voiceAdapterCreator,
      // The bot must NOT be deafened or Discord sends it no audio. It mutes
      // itself because it never speaks.
      selfDeaf: false,
      selfMute: true,
    });
    this.connection = connection;

    try {
      await entersState(connection, VoiceConnectionStatus.Ready, CONNECT_TIMEOUT_MS);
    } catch (err) {
      connection.destroy();
      this.info.state = "failed";
      this.info.ended_at = new Date().toISOString();
      this.saveInfo();
      throw new Error(
        `I couldn't connect to the voice channel "${this.opts.voiceChannel.name}" within 30 seconds. ` +
          "Check that I have the Connect permission for that channel and try again.",
        { cause: err },
      );
    }

    connection.receiver.speaking.on("start", (userId: string) => this.onSpeaking(userId));
    connection.on(VoiceConnectionStatus.Disconnected, () => void this.handleDisconnect());
    connection.on("error", (err) => logger.error({ err: String(err), session: this.id }, "Voice connection error"));

    // Pre-register everyone already in the channel so the start announcement can
    // list who is and isn't being recorded.
    for (const member of this.opts.voiceChannel.members.values()) this.classify(member.id);
    this.saveInfo();
    logger.info({ session: this.id, channel: this.opts.voiceChannel.name }, "Recording started");
  }

  /**
   * Decide whether a user may be recorded. Returns null when they may, or the
   * reason they may not. Also keeps session.json's participants/skipped up to date.
   */
  classify(userId: string): SkipReason | null {
    const member = this.opts.guild.members.cache.get(userId);
    let reason: SkipReason | null = null;
    if (this.info.skipped[userId] === "opted_out") reason = "opted_out";
    else if (member?.user.bot) reason = "bot";
    else if (this.opts.campaign.excluded.includes(userId)) reason = "excluded";
    else if (!this.opts.consent.hasConsented(this.guildId, userId)) reason = "not_opted_in";

    if (reason) {
      if (this.info.skipped[userId] !== reason) {
        this.info.skipped[userId] = reason;
        this.saveInfo();
      }
    } else if (!this.info.participants[userId]) {
      delete this.info.skipped[userId];
      this.info.participants[userId] = {
        display_name: member?.displayName ?? userId,
        username: member?.user.username ?? null,
      };
      this.saveInfo();
    }
    return reason;
  }

  private onSpeaking(userId: string): void {
    if (this.stopping || this.classify(userId)) return;
    let track = this.tracks.get(userId);
    if (!track) {
      track = new UserTrack(userId, this.opts.dir, this.startedAtMs, this.connection!.receiver, this.opts.silenceEndMs);
      this.tracks.set(userId, track);
    }
    track.onSpeakingStart();
  }

  /** Someone opted in mid-session: they'll be picked up on their next words. */
  refreshConsent(userId: string): void {
    if (this.info.skipped[userId] === "opted_out") delete this.info.skipped[userId];
    this.classify(userId);
  }

  /** Someone opted out mid-session: stop recording them and delete their audio. */
  async optOut(userId: string): Promise<void> {
    this.info.skipped[userId] = "opted_out";
    delete this.info.participants[userId];
    const track = this.tracks.get(userId);
    this.tracks.delete(userId);
    if (track) await track.deleteAll();
    this.saveInfo();
  }

  /** Snapshot for /scribe status and the web UI. */
  summary() {
    return {
      id: this.id,
      campaign: this.campaign.slug,
      campaignName: this.campaign.name,
      guildId: this.guildId,
      voiceChannel: this.voiceChannel.name,
      startedAt: this.info.started_at,
      elapsedMs: Date.now() - this.startedAtMs,
      recording: Object.entries(this.info.participants).map(([id, p]) => ({
        id,
        name: p.display_name,
        utterances: this.tracks.get(id)?.utterances ?? 0,
      })),
      notRecording: Object.entries(this.info.skipped).map(([id, reason]) => ({
        id,
        name: this.opts.guild.members.cache.get(id)?.displayName ?? id,
        reason,
      })),
    };
  }

  /** Stop recording, flush every file, and mark the session as recorded. */
  async stop(interrupted = false): Promise<SessionInfo> {
    if (this.stopping) return this.info;
    this.stopping = true;
    await Promise.all([...this.tracks.values()].map((t) => t.stop()));
    try {
      this.connection?.destroy();
    } catch {
      /* already destroyed */
    }
    this.info.state = "recorded";
    this.info.ended_at = new Date().toISOString();
    if (interrupted) this.info.interrupted = true;
    this.saveInfo();
    logger.info({ session: this.id, participants: Object.keys(this.info.participants).length }, "Recording stopped");
    return this.info;
  }

  private async handleDisconnect(): Promise<void> {
    const connection = this.connection;
    if (!connection || this.stopping) return;
    try {
      // Discord often moves voice servers; if the connection starts reconnecting
      // within 5 s it will recover by itself (the recommended discord.js pattern).
      // Promise.any: recover if either state is reached; fail only if both time out.
      await Promise.any([
        entersState(connection, VoiceConnectionStatus.Signalling, 5_000),
        entersState(connection, VoiceConnectionStatus.Connecting, 5_000),
      ]);
      logger.warn({ session: this.id }, "Voice connection dropped; reconnecting");
    } catch {
      // Kicked from the channel, channel deleted, or network gone: save what we have.
      logger.error({ session: this.id }, "Voice connection lost; stopping and saving the recording");
      await this.stop(true);
      this.opts.onFatalDisconnect(this);
    }
  }

  private saveInfo(): void {
    const path = join(this.opts.dir, "session.json");
    const tmp = `${path}.tmp`;
    writeFileSync(tmp, JSON.stringify(this.info, null, 2));
    renameSync(tmp, path);
  }
}

/** A filesystem-safe, sortable, unique session id like 2026-12-14_1930_curse-of-strahd. */
export function makeSessionId(sessionsDir: string, campaignSlug: string, at = new Date()): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  const stamp = `${at.getFullYear()}-${pad(at.getMonth() + 1)}-${pad(at.getDate())}_${pad(at.getHours())}${pad(at.getMinutes())}`;
  let id = `${stamp}_${campaignSlug}`;
  for (let n = 2; existsSync(join(sessionsDir, id)); n++) id = `${stamp}_${campaignSlug}-${n}`;
  return id;
}
