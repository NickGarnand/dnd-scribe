/**
 * Minimal Ogg Opus file writer (RFC 3533 container + RFC 7845 Opus mapping).
 *
 * Why write our own: Discord already gives us compressed Opus packets, so the
 * cheapest and most faithful way to store them is to wrap them in an Ogg
 * container as-is. That needs no transcoding, no ffmpeg and no native code, and
 * produces standard .ogg files that VLC, Audacity, libsndfile and Whisper can all
 * read. prism-media's Ogg muxer only exists in an unreleased 2.x alpha.
 */
import { createWriteStream, type WriteStream } from "node:fs";
import { opusPacketSamples } from "./opus.js";

// --- CRC32 as used by Ogg (polynomial 0x04c11db7, no reflection, init 0) -----
const CRC_TABLE = (() => {
  const table = new Uint32Array(256);
  for (let i = 0; i < 256; i++) {
    let r = i << 24;
    for (let j = 0; j < 8; j++) r = r & 0x80000000 ? (r << 1) ^ 0x04c11db7 : r << 1;
    table[i] = r >>> 0;
  }
  return table;
})();

export function oggCrc32(data: Buffer): number {
  let crc = 0;
  for (const byte of data) crc = ((crc << 8) ^ CRC_TABLE[((crc >>> 24) ^ byte) & 0xff]!) >>> 0;
  return crc >>> 0;
}

const HEADER_TYPE_BOS = 0x02; // first page of the stream
const HEADER_TYPE_EOS = 0x04; // last page of the stream

/** Opus pre-skip recommended by RFC 7845 for 48 kHz encoders (3.25 ms). */
const PRE_SKIP = 312;
/** Flush a page after this many packets (~1 s of audio) to bound data loss on a crash. */
const PACKETS_PER_PAGE = 50;

export interface OggOpusWriterOptions {
  channels?: number;
  serial?: number;
  vendor?: string;
}

export class OggOpusWriter {
  private readonly out: WriteStream;
  private readonly serial: number;
  private sequence = 0;
  private granule = 0n;
  private pending: Buffer[] = [];
  private closed = false;
  /** Total audio written so far, in 48 kHz samples (excludes pre-skip). */
  samples = 0;

  constructor(path: string, opts: OggOpusWriterOptions = {}) {
    this.out = createWriteStream(path);
    this.serial = opts.serial ?? Math.floor(Math.random() * 0xffffffff);
    const channels = opts.channels ?? 2;

    // OpusHead identification header (RFC 7845, 5.1)
    const head = Buffer.alloc(19);
    head.write("OpusHead", 0, "ascii");
    head.writeUInt8(1, 8); // version
    head.writeUInt8(channels, 9);
    head.writeUInt16LE(PRE_SKIP, 10);
    head.writeUInt32LE(48000, 12); // original input sample rate (informational)
    head.writeInt16LE(0, 16); // output gain
    head.writeUInt8(0, 18); // channel mapping family 0 (mono/stereo)
    this.writePage([head], HEADER_TYPE_BOS, 0n);

    // OpusTags comment header (RFC 7845, 5.2)
    const vendor = Buffer.from(opts.vendor ?? "dnd-session-scribe", "utf8");
    const tags = Buffer.alloc(8 + 4 + vendor.length + 4);
    tags.write("OpusTags", 0, "ascii");
    tags.writeUInt32LE(vendor.length, 8);
    vendor.copy(tags, 12);
    tags.writeUInt32LE(0, 12 + vendor.length); // no user comments
    this.writePage([tags], 0, 0n);
  }

  /** Append one Opus packet. */
  write(packet: Buffer): void {
    if (this.closed) return;
    const n = opusPacketSamples(packet);
    this.samples += n;
    this.granule = BigInt(this.samples + PRE_SKIP);
    this.pending.push(packet);
    if (this.pending.length >= PACKETS_PER_PAGE) this.flushPage(0);
  }

  /** Duration written so far, in milliseconds. */
  get durationMs(): number {
    return Math.round(this.samples / 48);
  }

  /** Finish the file. Resolves once everything is on disk. */
  close(): Promise<void> {
    if (this.closed) return Promise.resolve();
    this.closed = true;
    // An Ogg stream must end with an EOS page, even if it carries no packets.
    this.flushPage(HEADER_TYPE_EOS, true);
    return new Promise((resolve, reject) => {
      this.out.once("error", reject);
      this.out.end(() => resolve());
    });
  }

  private flushPage(flags: number, force = false): void {
    if (this.pending.length === 0 && !force) return;
    const packets = this.pending;
    this.pending = [];
    this.writePage(packets, flags, this.granule);
  }

  private writePage(packets: Buffer[], headerType: number, granule: bigint): void {
    // Each packet is split into 255-byte "lacing" segments; a final segment < 255
    // marks the end of the packet. A page holds at most 255 segments.
    const segments: number[] = [];
    for (const p of packets) {
      let len = p.length;
      while (len >= 255) {
        segments.push(255);
        len -= 255;
      }
      segments.push(len);
    }
    if (segments.length > 255) {
      // Can't happen with Discord's small packets and PACKETS_PER_PAGE=50, but
      // split rather than write a corrupt page if it ever does.
      const half = Math.ceil(packets.length / 2);
      this.writePage(packets.slice(0, half), headerType & ~HEADER_TYPE_EOS, granule);
      this.writePage(packets.slice(half), headerType & ~HEADER_TYPE_BOS, granule);
      return;
    }
    const header = Buffer.alloc(27 + segments.length);
    header.write("OggS", 0, "ascii");
    header.writeUInt8(0, 4); // stream structure version
    header.writeUInt8(headerType, 5);
    header.writeBigUInt64LE(granule, 6);
    header.writeUInt32LE(this.serial, 14);
    header.writeUInt32LE(this.sequence++, 18);
    header.writeUInt32LE(0, 22); // CRC placeholder
    header.writeUInt8(segments.length, 26);
    Buffer.from(segments).copy(header, 27);
    const page = Buffer.concat([header, ...packets]);
    page.writeUInt32LE(oggCrc32(page), 22);
    this.out.write(page);
  }
}
