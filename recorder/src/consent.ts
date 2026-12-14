/**
 * Recording consent, per Discord server and user.
 *
 * Nobody is recorded unless they opted in. Opting in is remembered per server,
 * so players only have to click once, and they can opt out at any time with
 * /scribe optout (which also deletes their audio from a session in progress).
 */
import { mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";
import { logger } from "./logger.js";

interface ConsentRecord {
  optedIn: boolean;
  at: string;
}

type ConsentFile = Record<string, Record<string, ConsentRecord>>; // guild -> user -> record

export class ConsentStore {
  private data: ConsentFile = {};

  constructor(private readonly path: string) {
    try {
      this.data = JSON.parse(readFileSync(path, "utf8")) as ConsentFile;
    } catch (err) {
      if ((err as NodeJS.ErrnoException).code !== "ENOENT") {
        // A corrupt file must fail closed: treat everyone as not opted in.
        logger.error({ err: String(err), path }, "Could not read consent file; nobody counts as opted in");
      }
      this.data = {};
    }
  }

  hasConsented(guildId: string, userId: string): boolean {
    return this.data[guildId]?.[userId]?.optedIn === true;
  }

  set(guildId: string, userId: string, optedIn: boolean): void {
    this.data[guildId] ??= {};
    this.data[guildId][userId] = { optedIn, at: new Date().toISOString() };
    this.save();
  }

  private save(): void {
    mkdirSync(dirname(this.path), { recursive: true });
    const tmp = `${this.path}.tmp`;
    writeFileSync(tmp, JSON.stringify(this.data, null, 2));
    renameSync(tmp, this.path); // atomic replace
  }
}
