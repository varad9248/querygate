export interface ParsedSseEvent {
  event: string;
  data: Record<string, unknown>;
}

export function parseSseFrames(buffer: string): { events: ParsedSseEvent[]; remainder: string } {
  const events: ParsedSseEvent[] = [];
  const blocks = buffer.split("\n\n");
  const remainder = blocks.pop() ?? "";

  for (const block of blocks) {
    const lines = block.split("\n");
    const eventLine = lines.find((line) => line.startsWith("event:"));
    const dataLine = lines.find((line) => line.startsWith("data:"));
    if (!dataLine) continue;
    const rawJson = dataLine.slice(5).trim();
    if (!rawJson) continue;
    try {
      const data = JSON.parse(rawJson) as Record<string, unknown>;
      events.push({
        event: eventLine ? eventLine.slice(6).trim() : String(data.type ?? "message"),
        data,
      });
    } catch {
      events.push({
        event: "error",
        data: {
          type: "error",
          schema_version: "1.0",
          code: "parse_error",
          message: "Invalid SSE JSON frame",
        },
      });
    }
  }
  return { events, remainder };
}
