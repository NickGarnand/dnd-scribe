/**
 * Read-only view of the campaign YAML files that the Python side owns.
 *
 * The schema mirrors scribe/src/scribe/campaigns.py. The recorder only needs a
 * few fields: which Discord server a campaign belongs to, the default channels,
 * the DM, and who must never be recorded.
 */
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { parse } from "yaml";
import { z } from "zod";
import { logger } from "./logger.js";

// Discord ids are bigger than JavaScript's safe integer range, so an unquoted id in
// YAML must be parsed as a BigInt (see intAsBigInt below) to keep every digit.
const id = z
  .union([z.string(), z.number(), z.bigint()])
  .transform((v) => String(v).trim())
  .optional()
  .nullable()
  .transform((v) => (v ? v : undefined));

const campaignSchema = z.object({
  name: z.string(),
  discord: z
    .object({ guild_id: id, voice_channel_id: id, text_channel_id: id })
    .partial()
    .default({}),
  dm: z.object({ discord_id: id, name: z.string().optional() }).partial().default({}),
  players: z
    .array(z.object({ discord_id: id, name: z.string().optional(), character: z.string().nullish() }))
    .default([]),
  excluded: z.array(z.union([z.string(), z.number(), z.bigint()]).transform(String)).default([]),
});

export type Campaign = z.infer<typeof campaignSchema> & { slug: string };

export class CampaignDirectory {
  constructor(private readonly dir: string) {}

  /** All valid campaigns. Broken files are logged and skipped, never fatal. */
  list(): Campaign[] {
    let files: string[];
    try {
      files = readdirSync(this.dir).filter((f) => f.endsWith(".yaml") && !f.startsWith("_"));
    } catch {
      return [];
    }
    const result: Campaign[] = [];
    for (const file of files.sort()) {
      try {
        const raw = parse(readFileSync(join(this.dir, file), "utf8"), { intAsBigInt: true }) ?? {};
        result.push({ ...campaignSchema.parse(raw), slug: file.replace(/\.yaml$/, "") });
      } catch (err) {
        logger.warn({ file, err: String(err) }, "Skipping campaign file that could not be read");
      }
    }
    return result;
  }

  get(slug: string): Campaign | undefined {
    return this.list().find((c) => c.slug === slug);
  }

  /** Campaigns bound to a Discord server (plus unbound ones, which can be used anywhere). */
  forGuild(guildId: string): Campaign[] {
    return this.list().filter((c) => !c.discord.guild_id || c.discord.guild_id === guildId);
  }

  /**
   * Pick a campaign when the DM didn't name one: the only campaign for this server,
   * or the one whose default voice channel matches.
   */
  pickDefault(guildId: string, voiceChannelId?: string): Campaign | undefined {
    const candidates = this.forGuild(guildId);
    const byChannel = candidates.filter((c) => voiceChannelId && c.discord.voice_channel_id === voiceChannelId);
    if (byChannel.length === 1) return byChannel[0];
    const bound = candidates.filter((c) => c.discord.guild_id === guildId);
    if (bound.length === 1) return bound[0];
    return candidates.length === 1 ? candidates[0] : undefined;
  }
}
