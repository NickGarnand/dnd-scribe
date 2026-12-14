/**
 * Recorder settings, read from environment variables (and the repo's .env file).
 *
 * Validation happens once at startup so a typo in .env produces one clear
 * message instead of a confusing crash halfway through a session.
 */
import { existsSync } from "node:fs";
import { dirname, isAbsolute, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import dotenv from "dotenv";
import { z } from "zod";
import { normalizeLogLevel } from "./logger.js";

/** Repo root: recorder/src (or recorder/dist) -> recorder -> repo. */
export const REPO_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..", "..");

const envFile = resolve(REPO_ROOT, ".env");
if (existsSync(envFile)) dotenv.config({ path: envFile, quiet: true });

const snowflake = z
  .string({ error: "is missing" })
  .regex(/^\d{15,22}$/, "must be a Discord ID (a long number)");
const optionalSnowflake = z
  .string()
  .optional()
  .transform((v) => (v && v.trim() ? v.trim() : undefined))
  .pipe(snowflake.optional());

const schema = z.object({
  DISCORD_TOKEN: z
    .string({ error: "DISCORD_TOKEN is missing" })
    .min(50, "DISCORD_TOKEN looks too short. Copy the whole token from the Bot page."),
  DISCORD_CLIENT_ID: snowflake,
  DISCORD_DEV_GUILD_ID: optionalSnowflake,
  DATA_DIR: z.string().default("./data"),
  CAMPAIGNS_DIR: z.string().default("./config/campaigns"),
  RECORDER_HOST: z.string().default("127.0.0.1"),
  RECORDER_PORT: z.coerce.number().int().min(1).max(65535).default(8765),
  SCRIBE_URL: z.string().url().default("http://127.0.0.1:8000"),
  INTERNAL_API_TOKEN: z.string().optional(),
  /** End a speaking burst after this much silence. 1 s keeps sentences together. */
  SILENCE_END_MS: z.coerce.number().int().min(200).max(10000).default(1000),
  LOG_LEVEL: z.preprocess(
    (v) => normalizeLogLevel(typeof v === "string" ? v : undefined),
    z.enum(["trace", "debug", "info", "warn", "error", "fatal"]).default("info"),
  ),
});

export type Config = z.infer<typeof schema> & { dataDir: string; campaignsDir: string };

/** Turn relative folder paths into absolute ones, relative to the repo root. */
function abs(path: string): string {
  return isAbsolute(path) ? path : resolve(REPO_ROOT, path);
}

export function loadConfig(env: NodeJS.ProcessEnv = process.env): Config {
  const parsed = schema.safeParse(env);
  if (!parsed.success) {
    const lines = parsed.error.issues.map((i) => `  - ${i.path.join(".") || "setting"}: ${i.message}`);
    throw new Error(
      `Some settings in your .env file are missing or wrong:\n${lines.join("\n")}\n` +
        "How to fix it: open .env (copy .env.example if you don't have one), fill in the " +
        "values above, and start the recorder again. docs/discord-setup.md shows where each Discord value comes from.",
    );
  }
  return {
    ...parsed.data,
    dataDir: abs(parsed.data.DATA_DIR),
    campaignsDir: abs(parsed.data.CAMPAIGNS_DIR),
  };
}
