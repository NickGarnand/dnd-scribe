/**
 * One participant's audio during a session.
 *
 * Discord only sends packets while someone is talking. Each "speaking burst"
 * (talking until SILENCE_END_MS of quiet) becomes its own Ogg file named after
 * its start offset from the beginning of the session, in milliseconds:
 *
 *   audio/<discord_user_id>/0000123456.ogg   -> started 2 min 03.456 s in
 *
 * This gives the transcriber natural, sentence-sized chunks with exact
 * timestamps, so no voice-activity detection or re-chunking is needed, and a
 * crash only ever loses the burst that was being written.
 */
import { mkdirSync, rmSync, unlinkSync } from "node:fs";
import { join } from "node:path";
import { EndBehaviorType, type AudioReceiveStream, type VoiceReceiver } from "@discordjs/voice";
import { logger } from "./logger.js";
import { OggOpusWriter } from "./ogg.js";
import { SILENCE_FRAME } from "./opus.js";

/** Drop bursts shorter than this: coughs, clicks, keyboard noise. */
const MIN_UTTERANCE_MS = 300;
/** After this long, start a new file at the next natural pause... */
const SOFT_MAX_UTTERANCE_MS = 90_000;
/** ...and after this long, start a new file no matter what. */
const HARD_MAX_UTTERANCE_MS = 180_000;
/** A pause at least this long counts as "natural" for splitting files. */
const SPLIT_GAP_MS = 200;
const FRAME_MS = 20;

export function offsetFileName(offsetMs: number): string {
  return `${String(Math.max(0, Math.round(offsetMs))).padStart(10, "0")}.ogg`;
}

export class UserTrack {
  readonly dir: string;
  private stream: AudioReceiveStream | undefined;
  private writer: OggOpusWriter | undefined;
  private writerPath = "";
  private lastPacketAt = 0;
  private readonly pendingCloses = new Set<Promise<void>>();
  private stopped = false;
  utterances = 0;

  constructor(
    readonly userId: string,
    sessionDir: string,
    private readonly sessionStartMs: number,
    private readonly receiver: VoiceReceiver,
    private readonly silenceEndMs: number,
    private readonly now: () => number = Date.now,
  ) {
    this.dir = join(sessionDir, "audio", userId);
    mkdirSync(this.dir, { recursive: true });
  }

  /** Called when Discord reports this user started speaking. */
  onSpeakingStart(): void {
    if (this.stopped || this.stream) return;
    const stream = this.receiver.subscribe(this.userId, {
      end: { behavior: EndBehaviorType.AfterSilence, duration: this.silenceEndMs },
    });
    this.stream = stream;
    stream.on("data", (packet: Buffer) => this.onPacket(packet));
    stream.once("error", (err) => {
      // Usually a DAVE decryption hiccup during a key change. Losing one burst is
      // better than crashing: close what we have and resubscribe on the next burst.
      logger.warn({ userId: this.userId, err: String(err) }, "Audio stream error; continuing");
      this.endBurst();
    });
    stream.once("end", () => this.endBurst());
    stream.once("close", () => this.endBurst());
  }

  /** Exposed for tests: feed one Opus packet as if it came from Discord. */
  onPacket(packet: Buffer): void {
    if (this.stopped) return;
    const t = this.now();
    const gap = this.lastPacketAt ? t - this.lastPacketAt : 0;

    if (this.writer) {
      const d = this.writer.durationMs;
      if ((d >= SOFT_MAX_UTTERANCE_MS && gap >= SPLIT_GAP_MS) || d >= HARD_MAX_UTTERANCE_MS) {
        this.closeWriter();
      }
    }

    if (!this.writer) {
      this.openWriter(t);
    } else if (gap > FRAME_MS * 3) {
      // Discord stops sending packets during short pauses. Fill the gap with
      // silence so timestamps inside a long burst stay true to the wall clock.
      const frames = Math.min(Math.round(gap / FRAME_MS) - 1, Math.ceil(this.silenceEndMs / FRAME_MS));
      for (let i = 0; i < frames; i++) this.writer.write(SILENCE_FRAME);
    }
    this.writer!.write(packet);
    this.lastPacketAt = t;
  }

  private openWriter(t: number): void {
    this.writerPath = join(this.dir, offsetFileName(t - this.sessionStartMs));
    this.writer = new OggOpusWriter(this.writerPath);
    this.utterances++;
  }

  private closeWriter(): void {
    const writer = this.writer;
    const path = this.writerPath;
    this.writer = undefined;
    if (!writer) return;
    const tooShort = writer.durationMs < MIN_UTTERANCE_MS;
    const done = writer
      .close()
      .then(() => {
        if (tooShort) {
          unlinkSync(path);
          this.utterances--;
        }
      })
      .catch((err) => logger.error({ path, err: String(err) }, "Failed to finish audio file"))
      .finally(() => this.pendingCloses.delete(done));
    this.pendingCloses.add(done);
  }

  private endBurst(): void {
    if (this.stream) {
      this.stream.removeAllListeners("data");
      if (!this.stream.destroyed) this.stream.destroy();
    }
    this.stream = undefined;
    this.lastPacketAt = 0;
    this.closeWriter();
  }

  /** Stop recording this user and wait until every file is fully written. */
  async stop(): Promise<void> {
    this.stopped = true;
    this.endBurst();
    await Promise.all([...this.pendingCloses]);
  }

  /** Stop and delete everything recorded for this user (used on opt-out). */
  async deleteAll(): Promise<void> {
    await this.stop();
    rmSync(this.dir, { recursive: true, force: true });
  }
}
