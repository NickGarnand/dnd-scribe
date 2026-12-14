/** Tiny Ogg demuxer used only by tests to check what OggOpusWriter produced. */
import { oggCrc32 } from "../src/ogg.js";

export interface OggPage {
  headerType: number;
  granule: bigint;
  serial: number;
  sequence: number;
  crcOk: boolean;
  packets: Buffer[];
}

export function readOggPages(file: Buffer): OggPage[] {
  const pages: OggPage[] = [];
  let pos = 0;
  let partial: Buffer[] = [];
  while (pos < file.length) {
    if (file.toString("ascii", pos, pos + 4) !== "OggS") throw new Error(`Bad capture at ${pos}`);
    const nSeg = file[pos + 26]!;
    const lacing = file.subarray(pos + 27, pos + 27 + nSeg);
    const bodyLen = lacing.reduce((a, b) => a + b, 0);
    const total = 27 + nSeg + bodyLen;
    const page = Buffer.from(file.subarray(pos, pos + total));
    const storedCrc = page.readUInt32LE(22);
    page.writeUInt32LE(0, 22);
    const packets: Buffer[] = [];
    let off = pos + 27 + nSeg;
    for (const seg of lacing) {
      partial.push(file.subarray(off, off + seg));
      off += seg;
      if (seg < 255) {
        packets.push(Buffer.concat(partial));
        partial = [];
      }
    }
    pages.push({
      headerType: file[pos + 5]!,
      granule: file.readBigUInt64LE(pos + 6),
      serial: file.readUInt32LE(pos + 14),
      sequence: file.readUInt32LE(pos + 18),
      crcOk: oggCrc32(page) === storedCrc,
      packets,
    });
    pos += total;
  }
  return pages;
}

/** All audio packets (skipping OpusHead and OpusTags). */
export function audioPackets(file: Buffer): Buffer[] {
  return readOggPages(file).flatMap((p) => p.packets).slice(2);
}
