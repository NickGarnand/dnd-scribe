/**
 * Helpers for raw Opus packets as delivered by Discord.
 *
 * Discord sends one Opus packet per RTP packet, normally 20 ms of 48 kHz audio.
 * We never decode audio in the recorder (that would need a native Opus library
 * and a lot of CPU); we only need to know how long each packet is so the Ogg
 * timestamps (granule positions) are correct.
 */

/** Discord's "silence" packet: a 20 ms Opus frame that decodes to silence. */
export const SILENCE_FRAME = Buffer.from([0xf8, 0xff, 0xfe]);

/** Samples per frame at 48 kHz for each of the 32 TOC configurations (RFC 6716, 3.1). */
const FRAME_SAMPLES: number[] = [
  // SILK-only NB, MB, WB: 10, 20, 40, 60 ms
  480, 960, 1920, 2880, 480, 960, 1920, 2880, 480, 960, 1920, 2880,
  // Hybrid SWB, FB: 10, 20 ms
  480, 960, 480, 960,
  // CELT-only NB, WB, SWB, FB: 2.5, 5, 10, 20 ms
  120, 240, 480, 960, 120, 240, 480, 960, 120, 240, 480, 960, 120, 240, 480, 960,
];

/**
 * Number of 48 kHz samples in an Opus packet, read from its TOC byte.
 * Falls back to 960 (20 ms, Discord's default) for malformed packets so a single
 * bad packet can't corrupt the timeline.
 */
export function opusPacketSamples(packet: Buffer): number {
  if (packet.length < 1) return 960;
  const toc = packet[0]!;
  const perFrame = FRAME_SAMPLES[toc >> 3] ?? 960;
  const code = toc & 0x03;
  let frames: number;
  if (code === 0) frames = 1;
  else if (code === 1 || code === 2) frames = 2;
  else {
    if (packet.length < 2) return 960;
    frames = packet[1]! & 0x3f;
    if (frames === 0) return 960;
  }
  const total = perFrame * frames;
  // Opus packets are at most 120 ms long; anything else is corrupt.
  return total > 0 && total <= 5760 ? total : 960;
}
