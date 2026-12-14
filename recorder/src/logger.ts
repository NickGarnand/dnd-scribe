import pino from "pino";

/**
 * Structured logger. Pretty, human-readable output when run in a terminal;
 * JSON lines otherwise (Docker), which log tools can parse.
 */
export const logger = pino({
  level: process.env.LOG_LEVEL ?? "info",
  base: { svc: "recorder" },
  ...(process.stdout.isTTY
    ? { transport: { target: "pino-pretty", options: { translateTime: "HH:MM:ss", ignore: "pid,hostname,svc" } } }
    : {}),
});
