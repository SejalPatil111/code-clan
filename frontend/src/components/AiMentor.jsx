import { useEffect, useRef, useState } from "react";
import {
  Sparkles,
  Plus,
  Trash2,
  Send,
  Copy,
  Check,
  Eraser,
  Code2,
  AlertTriangle,
  MessageSquare,
  Loader2,
} from "lucide-react";
import {
  clearMentorConversation,
  createMentorConversation,
  deleteMentorConversation,
  fetchMentorConversation,
  fetchMentorConversations,
  fetchMentorStatus,
  sendMentorMessage,
} from "../api";

const STARTER_PROMPTS = [
  "Explain how binary search works at a Beginner level with a small example.",
  "Why does Python throw IndexError: list index out of range? How do I debug it?",
  "Give me a hint (not the full solution) for finding two numbers that sum to a target in O(n).",
  "Explain the difference between stack and queue and when to use each.",
];

/**
 * Lightweight, safe Markdown-ish renderer (no dangerouslySetInnerHTML -> zero XSS risk).
 * Splits fenced ```lang ... ``` blocks with copy buttons and renders inline `code` and **bold**.
 */
function FormattedMessage({ content }) {
  const [copiedIdx, setCopiedIdx] = useState(null);
  const parts = [];
  const fenceRegex = /```([a-zA-Z0-9_+-]*)\n([\s\S]*?)```/g;
  let lastIndex = 0;
  let match;
  while ((match = fenceRegex.exec(content)) !== null) {
    if (match.index > lastIndex) {
      parts.push({ type: "text", value: content.slice(lastIndex, match.index) });
    }
    parts.push({ type: "code", lang: match[1] || "code", value: match[2].replace(/\n$/, "") });
    lastIndex = fenceRegex.lastIndex;
  }
  if (lastIndex < content.length) {
    parts.push({ type: "text", value: content.slice(lastIndex) });
  }

  const renderInline = (line, keyPrefix) => {
    const tokens = line.split(/(`[^`]+`|\*\*[^*]+\*\*)/g);
    return tokens.map((tok, i) => {
      if (tok.startsWith("`") && tok.endsWith("`") && tok.length > 2) {
        return (
          <code
            key={`${keyPrefix}-${i}`}
            style={{
              background: "rgba(15,23,42,0.08)",
              padding: "1px 5px",
              borderRadius: 4,
              fontFamily: "Consolas, monospace",
              fontSize: "0.9em",
            }}
          >
            {tok.slice(1, -1)}
          </code>
        );
      }
      if (tok.startsWith("**") && tok.endsWith("**") && tok.length > 4) {
        return <strong key={`${keyPrefix}-${i}`}>{tok.slice(2, -2)}</strong>;
      }
      return <span key={`${keyPrefix}-${i}`}>{tok}</span>;
    });
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
      {parts.map((part, idx) => {
        if (part.type === "code") {
          return (
            <div
              key={idx}
              style={{
                borderRadius: 8,
                overflow: "hidden",
                border: "1px solid #334155",
                background: "#0f172a",
                color: "#e2e8f0",
              }}
            >
              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  alignItems: "center",
                  padding: "6px 12px",
                  background: "#1e293b",
                  fontSize: 11,
                  color: "#94a3b8",
                  textTransform: "uppercase",
                  letterSpacing: 0.5,
                }}
              >
                <span>{part.lang}</span>
                <button
                  type="button"
                  onClick={() => {
                    navigator.clipboard?.writeText(part.value);
                    setCopiedIdx(idx);
                    setTimeout(() => setCopiedIdx(null), 1500);
                  }}
                  style={{
                    background: "transparent",
                    border: "none",
                    color: "#cbd5e1",
                    cursor: "pointer",
                    display: "inline-flex",
                    alignItems: "center",
                    gap: 4,
                    fontSize: 11,
                  }}
                >
                  {copiedIdx === idx ? <Check size={12} /> : <Copy size={12} />}
                  {copiedIdx === idx ? "Copied" : "Copy code"}
                </button>
              </div>
              <pre
                style={{
                  margin: 0,
                  padding: "12px 14px",
                  overflowX: "auto",
                  fontSize: 13,
                  lineHeight: 1.5,
                  fontFamily: "Consolas, 'Fira Code', monospace",
                }}
              >
                <code>{part.value}</code>
              </pre>
            </div>
          );
        }

        return (
          <div key={idx} style={{ whiteSpace: "pre-wrap", lineHeight: 1.65 }}>
            {part.value.split("\n").map((line, lIdx, arr) => (
              <span key={lIdx}>
                {renderInline(line, `${idx}-${lIdx}`)}
                {lIdx < arr.length - 1 ? "\n" : null}
              </span>
            ))}
          </div>
        );
      })}
    </div>
  );
}

export default function AiMentor({ currentUser }) {
  const [statusInfo, setStatusInfo] = useState(null);
  const [conversations, setConversations] = useState([]);
  const [activeId, setActiveId] = useState(null);
  const [messages, setMessages] = useState([]);
  const [activeTitle, setActiveTitle] = useState("New conversation");

  const [input, setInput] = useState("");
  const [codeSnippet, setCodeSnippet] = useState("");
  const [showCodeBox, setShowCodeBox] = useState(false);
  const [level, setLevel] = useState("beginner");
  const [language, setLanguage] = useState("");

  const [loadingList, setLoadingList] = useState(true);
  const [loadingChat, setLoadingChat] = useState(false);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState(null);
  const [copiedMsgId, setCopiedMsgId] = useState(null);

  const endRef = useRef(null);

  const scrollToBottom = () => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  };

  useEffect(() => {
    scrollToBottom();
  }, [messages, sending]);

  useEffect(() => {
    let active = true;
    Promise.all([fetchMentorStatus(), fetchMentorConversations()])
      .then(([st, list]) => {
        if (!active) return;
        setStatusInfo(st);
        setConversations(list);
        if (list.length > 0) {
          setActiveId((prev) => prev || list[0].id);
        }
      })
      .catch((err) => {
        if (active) setError(err.message);
      })
      .finally(() => {
        if (active) setLoadingList(false);
      });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    if (!activeId) {
      Promise.resolve().then(() => {
        if (!cancelled) {
          setMessages([]);
          setActiveTitle("New conversation");
        }
      });
      return () => {
        cancelled = true;
      };
    }
    Promise.resolve()
      .then(() => {
        if (!cancelled) setLoadingChat(true);
        return fetchMentorConversation(activeId);
      })
      .then((detail) => {
        if (cancelled) return;
        setMessages(detail.messages || []);
        setActiveTitle(detail.title || "New conversation");
      })
      .catch((err) => {
        if (!cancelled) setError(err.message);
      })
      .finally(() => {
        if (!cancelled) setLoadingChat(false);
      });
    return () => {
      cancelled = true;
    };
  }, [activeId]);

  const handleNewChat = async () => {
    if (sending) return;
    setError(null);
    try {
      const conv = await createMentorConversation();
      setConversations((prev) => [
        { id: conv.id, title: conv.title, created_at: conv.created_at, updated_at: conv.updated_at, message_count: 0 },
        ...prev,
      ]);
      setActiveId(conv.id);
      setMessages([]);
      setActiveTitle(conv.title);
    } catch (err) {
      setError(err.message);
    }
  };

  const handleClearChat = async () => {
    if (!activeId || sending) return;
    if (!window.confirm("Clear all messages in this conversation?")) return;
    setError(null);
    try {
      const cleared = await clearMentorConversation(activeId);
      setMessages([]);
      setActiveTitle(cleared.title);
      setConversations((prev) => prev.map((c) => (c.id === activeId ? { ...c, title: cleared.title, message_count: 0 } : c)));
    } catch (err) {
      setError(err.message);
    }
  };

  const handleDeleteChat = async (convId, e) => {
    e.stopPropagation();
    if (sending) return;
    if (!window.confirm("Delete this conversation permanently?")) return;
    setError(null);
    try {
      await deleteMentorConversation(convId);
      setConversations((prev) => {
        const next = prev.filter((c) => c.id !== convId);
        if (activeId === convId) {
          setActiveId(next[0]?.id || null);
        }
        return next;
      });
    } catch (err) {
      setError(err.message);
    }
  };

  const handleSend = async (e, overrideText = null) => {
    if (e) e.preventDefault();
    const promptText = (overrideText !== null ? overrideText : input).trim();
    if (!promptText || sending) return;

    setError(null);
    setSending(true);
    try {
      let targetId = activeId;
      if (!targetId) {
        const created = await createMentorConversation();
        targetId = created.id;
        setActiveId(targetId);
        setConversations((prev) => [
          { id: created.id, title: created.title, created_at: created.created_at, updated_at: created.updated_at, message_count: 0 },
          ...prev,
        ]);
      }

      const res = await sendMentorMessage(targetId, {
        message: promptText,
        level,
        language: language || null,
        code: showCodeBox && codeSnippet.trim() ? codeSnippet : null,
      });

      setMessages((prev) => [...prev, res.user_message, res.assistant_message]);
      setActiveTitle(res.title);
      setInput("");
      if (showCodeBox) {
        setCodeSnippet("");
        setShowCodeBox(false);
      }
      setStatusInfo((prev) => (prev ? { ...prev, daily_used: res.daily_used, daily_limit: res.daily_limit } : prev));
      setConversations((prev) => {
        const rest = prev.filter((c) => c.id !== targetId);
        const existing = prev.find((c) => c.id === targetId);
        return [
          {
            id: targetId,
            title: res.title,
            created_at: existing?.created_at,
            updated_at: new Date().toISOString(),
            message_count: (existing?.message_count || 0) + 2,
          },
          ...rest,
        ];
      });
    } catch (err) {
      setError(err.message);
    } finally {
      setSending(false);
    }
  };

  const copyMessage = (msg) => {
    navigator.clipboard?.writeText(msg.content);
    setCopiedMsgId(msg.id);
    setTimeout(() => setCopiedMsgId(null), 1500);
  };

  return (
    <div style={{ display: "grid", gridTemplateColumns: "minmax(220px, 260px) 1fr", gap: 16, minHeight: "72vh" }}>
      {/* SIDEBAR: PRIVATE CONVERSATIONS */}
      <div className="card" style={{ display: "flex", flexDirection: "column", padding: 14, gap: 10 }}>
        <button type="button" className="btn btn-primary" style={{ width: "100%", justifyContent: "center" }} onClick={handleNewChat} disabled={sending}>
          <Plus size={15} /> New Conversation
        </button>

        <div style={{ fontSize: 11, color: "var(--text-muted)", padding: "2px 4px" }}>
          Private to <strong>{currentUser.name}</strong>
        </div>

        <div style={{ flex: 1, overflowY: "auto", display: "flex", flexDirection: "column", gap: 6, maxHeight: "58vh" }}>
          {loadingList ? (
            <div style={{ fontSize: 13, color: "var(--text-muted)", padding: 8 }}>Loading chats...</div>
          ) : conversations.length === 0 ? (
            <div style={{ fontSize: 13, color: "var(--text-muted)", padding: 8 }}>
              No conversations yet. Ask a programming question to begin.
            </div>
          ) : (
            conversations.map((c) => {
              const selected = c.id === activeId;
              return (
                <div
                  key={c.id}
                  onClick={() => !sending && setActiveId(c.id)}
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    gap: 8,
                    padding: "9px 10px",
                    borderRadius: 8,
                    cursor: "pointer",
                    background: selected ? "var(--accent-light, #eff6ff)" : "transparent",
                    border: selected ? "1px solid var(--accent, #2563eb)" : "1px solid transparent",
                  }}
                >
                  <div style={{ display: "flex", alignItems: "center", gap: 8, minWidth: 0 }}>
                    <MessageSquare size={14} style={{ flexShrink: 0, color: selected ? "var(--accent)" : "var(--text-muted)" }} />
                    <span
                      style={{
                        fontSize: 13,
                        fontWeight: selected ? 600 : 400,
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                        whiteSpace: "nowrap",
                      }}
                      title={c.title}
                    >
                      {c.title}
                    </span>
                  </div>
                  <button
                    type="button"
                    onClick={(e) => handleDeleteChat(c.id, e)}
                    title="Delete conversation"
                    style={{
                      background: "transparent",
                      border: "none",
                      color: "var(--text-muted)",
                      cursor: "pointer",
                      padding: 2,
                      flexShrink: 0,
                    }}
                  >
                    <Trash2 size={13} />
                  </button>
                </div>
              );
            })
          )}
        </div>
      </div>

      {/* MAIN CHAT PANEL */}
      <div className="card" style={{ display: "flex", flexDirection: "column", padding: 0, overflow: "hidden", minHeight: "72vh" }}>
        {/* Header */}
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            flexWrap: "wrap",
            gap: 10,
            padding: "14px 18px",
            borderBottom: "1px solid var(--border)",
            background: "var(--bg-subtle, #f8fafc)",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <div
              style={{
                width: 34,
                height: 34,
                borderRadius: 10,
                background: "var(--accent-light, #eff6ff)",
                color: "var(--accent, #2563eb)",
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
              }}
            >
              <Sparkles size={18} />
            </div>
            <div>
              <div style={{ fontWeight: 700, fontSize: 15 }}>{activeTitle}</div>
              <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
                Educational hints &amp; debugging guidance · Powered by {statusInfo?.model || "Gemini Flash"}
                {statusInfo ? ` · ${statusInfo.daily_used}/${statusInfo.daily_limit} today` : ""}
              </div>
            </div>
          </div>

          <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
            <select
              className="form-select"
              style={{ fontSize: 12, padding: "5px 8px" }}
              value={level}
              onChange={(e) => setLevel(e.target.value)}
              title="Explanation depth"
            >
              <option value="beginner">Level: Beginner</option>
              <option value="intermediate">Level: Intermediate</option>
              <option value="advanced">Level: Advanced</option>
            </select>

            <select
              className="form-select"
              style={{ fontSize: 12, padding: "5px 8px" }}
              value={language}
              onChange={(e) => setLanguage(e.target.value)}
              title="Programming language"
            >
              <option value="">Language: Auto</option>
              <option value="Python">Python</option>
              <option value="Java">Java</option>
              <option value="C">C</option>
              <option value="C++">C++</option>
              <option value="JavaScript">JavaScript</option>
            </select>

            {activeId && messages.length > 0 && (
              <button type="button" className="btn btn-outline btn-sm" onClick={handleClearChat} disabled={sending}>
                <Eraser size={13} /> Clear
              </button>
            )}
          </div>
        </div>

        {/* Configuration notice if GEMINI_API_KEY is not set */}
        {statusInfo && !statusInfo.configured && (
          <div
            style={{
              padding: "10px 16px",
              background: "#fffbeb",
              borderBottom: "1px solid #fde68a",
              color: "#92400e",
              fontSize: 13,
              display: "flex",
              alignItems: "center",
              gap: 8,
            }}
          >
            <AlertTriangle size={15} />
            <span>
              <strong>Gemini API key not configured.</strong> Set <code>GEMINI_API_KEY</code> in the backend{" "}
              <code>.env</code> file and restart FastAPI to enable live AI responses.
            </span>
          </div>
        )}

        {/* Messages */}
        <div style={{ flex: 1, overflowY: "auto", padding: 18, display: "flex", flexDirection: "column", gap: 14, maxHeight: "54vh" }}>
          {loadingChat ? (
            <div style={{ color: "var(--text-muted)", fontSize: 13 }}>Loading conversation...</div>
          ) : messages.length === 0 ? (
            <div style={{ margin: "auto", maxWidth: 580, textAlign: "center", padding: "16px 8px" }}>
              <Sparkles size={32} style={{ color: "var(--accent)", marginBottom: 10 }} />
              <h4 style={{ fontSize: 17, fontWeight: 700, marginBottom: 6 }}>Ask CodeClan AI Mentor</h4>
              <p style={{ fontSize: 13, color: "var(--text-muted)", lineHeight: 1.6, marginBottom: 16 }}>
                Get step-by-step explanations, debugging help, and incremental hints for Python, Java, C, C++,
                JavaScript, and Data Structures &amp; Algorithms. Note: AI Mentor does not execute code — use the
                Coding Playground to run and grade submissions.
              </p>
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8, textAlign: "left" }}>
                {STARTER_PROMPTS.map((sp, i) => (
                  <button
                    key={i}
                    type="button"
                    onClick={() => handleSend(null, sp)}
                    disabled={sending}
                    style={{
                      padding: "10px 12px",
                      borderRadius: 8,
                      border: "1px solid var(--border)",
                      background: "var(--bg-subtle, #f8fafc)",
                      cursor: "pointer",
                      fontSize: 12,
                      color: "var(--text-main)",
                      lineHeight: 1.4,
                      textAlign: "left",
                    }}
                  >
                    {sp}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            messages.map((m) => {
              const isUser = m.role === "user";
              return (
                <div
                  key={m.id}
                  style={{
                    display: "flex",
                    flexDirection: "column",
                    alignItems: isUser ? "flex-end" : "flex-start",
                  }}
                >
                  <div
                    style={{
                      maxWidth: "86%",
                      padding: "12px 15px",
                      borderRadius: 12,
                      background: isUser ? "var(--accent, #2563eb)" : "var(--bg-subtle, #f8fafc)",
                      color: isUser ? "#ffffff" : "var(--text-main, #0f172a)",
                      border: isUser ? "none" : "1px solid var(--border)",
                      fontSize: 13.5,
                    }}
                  >
                    <FormattedMessage content={m.content} />
                  </div>
                  {!isUser && (
                    <button
                      type="button"
                      onClick={() => copyMessage(m)}
                      style={{
                        marginTop: 4,
                        background: "transparent",
                        border: "none",
                        color: "var(--text-muted)",
                        fontSize: 11,
                        cursor: "pointer",
                        display: "inline-flex",
                        alignItems: "center",
                        gap: 4,
                      }}
                    >
                      {copiedMsgId === m.id ? <Check size={12} /> : <Copy size={12} />}
                      {copiedMsgId === m.id ? "Copied response" : "Copy response"}
                    </button>
                  )}
                </div>
              );
            })
          )}

          {sending && (
            <div style={{ display: "flex", alignItems: "center", gap: 8, color: "var(--text-muted)", fontSize: 13 }}>
              <Loader2 size={15} className="spin" /> AI Mentor is thinking...
            </div>
          )}
          <div ref={endRef} />
        </div>

        {/* Error banner */}
        {error && (
          <div style={{ padding: "8px 16px", background: "#fef2f2", borderTop: "1px solid #fecaca", color: "#991b1b", fontSize: 13 }}>
            {error}
          </div>
        )}

        {/* Input form */}
        <form onSubmit={handleSend} style={{ padding: 14, borderTop: "1px solid var(--border)", background: "#ffffff" }}>
          {showCodeBox && (
            <div style={{ marginBottom: 8 }}>
              <textarea
                className="form-input"
                rows={4}
                style={{ fontFamily: "Consolas, monospace", fontSize: 12.5, width: "100%" }}
                placeholder="Paste your code snippet or compiler error here..."
                value={codeSnippet}
                onChange={(e) => setCodeSnippet(e.target.value)}
                disabled={sending}
              />
            </div>
          )}
          <div style={{ display: "flex", gap: 8, alignItems: "flex-end" }}>
            <button
              type="button"
              className="btn btn-outline"
              onClick={() => setShowCodeBox((v) => !v)}
              title="Attach a code snippet"
              disabled={sending}
            >
              <Code2 size={15} /> {showCodeBox ? "Hide Code" : "Code"}
            </button>
            <textarea
              className="form-input"
              rows={2}
              style={{ flex: 1, resize: "vertical", minHeight: 42 }}
              placeholder="Ask a programming question, paste an error, or request a hint..."
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  handleSend();
                }
              }}
              disabled={sending}
            />
            <button type="submit" className="btn btn-primary" disabled={sending || !input.trim()}>
              <Send size={15} /> {sending ? "Sending..." : "Send"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
