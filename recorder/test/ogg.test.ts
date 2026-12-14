import { mkdtempSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { OggOpusWriter } from "../src/ogg.js";
import { opusPacketSamples, SILENCE_FRAME } from "../src/opus.js";
import { audioPackets, readOggPages } from "./oggUtil.js";

const fixture = readFileSync(join(import.meta.dirname, "fixtures", "tone.ogg"));

describe("opusPacketSamples", () => {
  it("reads 20 ms frames", () => {
    expect(opusPacketSamples(SILENCE_FRAME)).toBe(960);
    for (const p of audioPackets(fixture)) expect(opusPacketSamples(p)).toBe(960);
  });
  it("handles code-3 multi-frame packets and garbage", () => {
    expect(opusPacketSamples(Buffer.from([0xfb, 0x03]))).toBe(2880); // 3 x 20 ms CELT
    expect(opusPacketSamples(Buffer.alloc(0))).toBe(960);
  });
});

describe("OggOpusWriter", () => {
  it("re-muxes Discord-style packets into a valid Ogg Opus file", async () => {
    const packets = audioPackets(fixture);
    const path = join(mkdtempSync(join(tmpdir(), "ogg-")), "out.ogg");
    const writer = new OggOpusWriter(path, { serial: 42 });
    for (const p of packets) writer.write(p);
    expect(writer.durationMs).toBe(packets.length * 20);
    await writer.close();

    const pages = readOggPages(readFileSync(path));
    expect(pages.every((p) => p.crcOk)).toBe(true);
    expect(pages[0]!.headerType & 0x02).toBe(0x02); // BOS
    expect(pages.at(-1)!.headerType & 0x04).toBe(0x04); // EOS
    expect(pages.map((p) => p.sequence)).toEqual(pages.map((_, i) => i));
    expect(pages[0]!.packets[0]!.toString("ascii", 0, 8)).toBe("OpusHead");
    expect(pages[1]!.packets[0]!.toString("ascii", 0, 8)).toBe("OpusTags");
    expect(audioPackets(readFileSync(path))).toEqual(packets);
    expect(pages.at(-1)!.granule).toBe(BigInt(packets.length * 960 + 312));
  });
});
