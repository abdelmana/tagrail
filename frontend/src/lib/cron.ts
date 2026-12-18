/** Common schedules offered next to a crontab field (agents, connectors). */
export const CRON_PRESETS = [
  { cron: "", key: "agents.cronManual" },
  { cron: "0 6 * * *", key: "agents.cronDaily" },
  { cron: "0 */4 * * *", key: "agents.cron4h" },
  { cron: "0 7 * * 1-5", key: "agents.cronWeekdays" },
  { cron: "0 6 * * 1", key: "agents.cronWeekly" },
] as const;
