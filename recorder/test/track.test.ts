import { EventEmitter } from "node:events";
import { mkdtempSync, readdirSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { VoiceReceiver } from "@discordjs/voice";
import { describe, expect, it } from "vitest";
import { offsetFileName, UserTrack } from "../src/track.js";
import { audioPackets } from "./oggUtil.js";

const fixture = readFileSync(join(import.meta.dirname, "fixtures", "tone.ogg"));
const PACKET = audioPackets(fixture)[10]!;

/** Stand-in for @discordjs/voice's AudioReceiveStream. */
class FakeStream extends EventEmitter {
  destroyed = false;
  destroy() {
    this.destroyed = true;
    this.emit("close");
  }
}

function setup() {
  let now = 1_000_000;
  const streams: FakeStream[] = [];
  const receiver = {
    subscribe: () => {
      const s = new FakeStream();
      streams.push(s);
      return s;
    },
  } as unknown as VoiceReceiver;
  const dir = mkdtempSync(join(tmpdir(), "track-"));
  const track = new UserTrack("222222222222222222", dir, now, receiver, 1000, () => now);
  return {
    track,
    streams,
    files: () => readdirSync(track.dir).sort(),
    advance: (ms: number) => (now += ms),
    talk(ms: number) {
      for (let t = 0; t < ms; t += 20) {
        track.onPacket(PACKET);
        now += 20;
      }
    },
  };
}

describe("UserTrack", () => {
  it("names files by offset from session start", () => {
    expect(offsetFileName(123456)).toBe("0000123456.ogg");
  });

  it("writes one file per speaking burst and fills short pauses with silence", async () => {
    const t = setup();
    t.advance(5000);
    t.track.onSpeakingStart();
    t.talk(1000);
    t.advance(400); // a short pause inside the burst
    t.talk(1000);
    t.streams[0]!.emit("end");
    await t.track.stop();
    expect(t.files()).toEqual(["0000005000.ogg"]);
    const packets = audioPackets(readFileSync(join(t.track.dir, "0000005000.ogg")));
    // 50 + 50 talking frames + ~19 silence frames for the 400 ms pause
    expect(packets.length).toBeGreaterThanOrEqual(118);
    expect(packets.length).toBeLessThanOrEqual(121);
  });

  it("drops bursts too short to be speech", async () => {
    const t = setup();
    t.track.onSpeakingStart();
    t.talk(100);
    t.streams[0]!.emit("end");
    await t.track.stop();
    expect(t.files()).toEqual([]);
  });

  it("splits very long monologues at a natural pause", async () => {
    const t = setup();
    t.track.onSpeakingStart();
    t.talk(95_000);
    t.advance(300);
    t.talk(5_000);
    await t.track.stop();
    expect(t.files()).toEqual(["0000000000.ogg", "0000095300.ogg"]);
  });

  it("deletes everything on opt-out", async () => {
    const t = setup();
    t.track.onSpeakingStart();
    t.talk(1000);
    await t.track.deleteAll();
    expect(() => readdirSync(t.track.dir)).toThrow();
  });
});
