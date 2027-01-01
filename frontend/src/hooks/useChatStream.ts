import { useState } from "react";
import type { ChatTurn } from "../types/chat";
import type { AnySDUIPayload, CitationItem, TokenResponse } from "../types/sdui";
import { parseSseFrames } from "../utils/sse";

export function useChatStream(apiBase: string, auth: TokenResponse | null) {
  const [query, setQuery] = useState("");
  const [streaming, setStreaming] = useState(false);
  const [turns, setTurns] = useState<ChatTurn[]>([]);

  function updateTurn(turnId: string, updater: (turn: ChatTurn) => ChatTurn) {
    setTurns((prev) => prev.map((t) => (t.id === turnId ? updater(t) : t)));
  }

  function resetChat() {
    setTurns([]);
  }

  function toggleSteps(turnId: string) {
    updateTurn(turnId, (t) => ({ ...t, stepsOpen: !t.stepsOpen }));
  }

  function selectCitation(turnId: string, id: string | null, scrollIntoView = false) {
    updateTurn(turnId, (t) => ({ ...t, expandedCitationId: id }));
    if (scrollIntoView && id) {
      document
        .getElementById(`source-${id}`)
        ?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  }

  async function sendQuestion(rawQuestion: string) {
    if (!auth || !rawQuestion.trim() || streaming) return;

    const question = rawQuestion.trim();
    const turnId = `turn-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    // Send at most the last 3 completed turns (6 messages) to match API max_length=6.
    // Include abstained turns using "(no answer found)" so follow-ups keep earlier context.
    const history = turns
      .filter((t) => !t.streaming)
      .slice(-3)
      .flatMap((t) => {
        const hasAbstain = t.components.some((c) => c.type === "abstain_notice");
        const assistantText = (
          t.answer.trim() || (hasAbstain ? "(no answer found)" : "(no answer found)")
        ).slice(0, 600);
        return [
          { role: "user" as const, content: t.question.slice(0, 600) },
          { role: "assistant" as const, content: assistantText },
        ];
      });

    setQuery("");
    setStreaming(true);
    setTurns((prev) => [
      ...prev,
      {
        id: turnId,
        question,
        steps: [],
        stepsOpen: true,
        answer: "",
        streaming: true,
        citations: [],
        expandedCitationId: null,
        components: [],
      },
    ]);

    try {
      const resp = await fetch(`${apiBase}/query/stream`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${auth.access_token}`,
        },
        body: JSON.stringify({ query: question, top_k: 5, history }),
      });

      if (!resp.ok || !resp.body) {
        let friendlyMessage = "Request failed. Please try again.";
        if (resp.status === 429) {
          friendlyMessage =
            "Demo is temporarily busy or rate-limited — please try again shortly.";
        } else {
          const err = await resp.json().catch(() => null);
          if (err && typeof err.detail === "string") {
            friendlyMessage = err.detail;
          }
        }
        updateTurn(turnId, (t) => ({
          ...t,
          streaming: false,
          components: [
            ...t.components,
            {
              schema_version: "1.0",
              type: "error",
              code: resp.status === 429 ? "rate_limited" : `http_${resp.status}`,
              message: friendlyMessage,
            },
          ],
        }));
        return;
      }

      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const { events, remainder } = parseSseFrames(buffer);
        buffer = remainder;

        for (const frame of events) {
          if (frame.event === "status") {
            const stepText = typeof frame.data.step === "string" ? frame.data.step : "";
            if (stepText) {
              updateTurn(turnId, (t) => ({ ...t, steps: [...t.steps, stepText] }));
            }
            continue;
          }

          const ev = frame.data as AnySDUIPayload;
          if (ev.type === "answer") {
            const delta = typeof ev.delta === "string" ? ev.delta : "";
            if (delta) {
              updateTurn(turnId, (t) => ({ ...t, answer: t.answer + delta }));
            }
          } else if (ev.type === "citation_list") {
            const list = Array.isArray(ev.citations) ? (ev.citations as CitationItem[]) : [];
            updateTurn(turnId, (t) => ({
              ...t,
              citations: list,
              expandedCitationId: list[0]?.chunk_id ?? null,
              components: [...t.components, ev],
            }));
          } else {
            updateTurn(turnId, (t) => ({
              ...t,
              components: [...t.components, ev],
            }));
          }
        }
      }
    } catch (err) {
      updateTurn(turnId, (t) => ({
        ...t,
        components: [
          ...t.components,
          {
            schema_version: "1.0",
            type: "error",
            code: "network_error",
            message: err instanceof Error ? err.message : "Stream error",
          },
        ],
      }));
    } finally {
      updateTurn(turnId, (t) => ({ ...t, streaming: false, stepsOpen: false }));
      setStreaming(false);
    }
  }

  return {
    query,
    setQuery,
    streaming,
    turns,
    sendQuestion,
    resetChat,
    toggleSteps,
    selectCitation,
  };
}
