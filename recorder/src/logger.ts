import pino from "pino";

/**
 * Structured logger. Pretty, human-readable output when run in a terminal;
 * JSON lines otherwise (Docker), which log tools can parse.
 */
/**
 * .env is shared with the Python service, which uses names like "INFO" and "WARNING".
 * Pino only knows lowercase names (and "warn"), so map them instead of failing at startup.
 */
export function normalizeLogLevel(value: string | undefined): string | undefined {
  if (!value || !value.trim()) return undefined;
  const v = value.trim().toLowerCase();
  const aliases: Record<string, string> = { warning: "warn", critical: "fatal" };
  return aliases[v] ?? v;
}

export const logger = pino({
  level: normalizeLogLevel(process.env.LOG_LEVEL) ?? "info",
  base: { svc: "recorder" },
  ...(process.stdout.isTTY
    ? { transport: { target: "pino-pretty", options: { translateTime: "HH:MM:ss", ignore: "pid,hostname,svc" } } }
    : {}),
});
