import { useMemo, useRef } from "react";
import { Download } from "lucide-react";
import { downloadSvgElement } from "./chartExport";

/**
 * Lightweight, zero-dependency responsive SVG charts with built-in
 * PNG (2x high-res), SVG (vector), and PDF (printable) download controls.
 */

export function DownloadableChartBox({ title = "Chart", children }) {
  const containerRef = useRef(null);
  const handleDownload = (fmt) => {
    const svg = containerRef.current?.querySelector("svg");
    if (svg) downloadSvgElement(svg, title, fmt);
  };

  return (
    <div ref={containerRef} data-chart-title={title}>
      <div style={{ display: "flex", justifyContent: "flex-end", gap: 4, marginBottom: 6 }}>
        <button type="button" className="btn btn-outline btn-sm" style={{ padding: "2px 7px", fontSize: 11 }} onClick={() => handleDownload("png")} title="Download High-Res PNG">
          <Download size={11} /> PNG
        </button>
        <button type="button" className="btn btn-outline btn-sm" style={{ padding: "2px 7px", fontSize: 11 }} onClick={() => handleDownload("svg")} title="Download Vector SVG">
          SVG
        </button>
        <button type="button" className="btn btn-outline btn-sm" style={{ padding: "2px 7px", fontSize: 11 }} onClick={() => handleDownload("pdf")} title="Print / Save as PDF">
          PDF
        </button>
      </div>
      {children}
    </div>
  );
}

export function BarChart({
  data = [],
  labelKey = "label",
  valueKey = "submissions",
  secondaryKey = null,
  color = "#4f46e5",
  secondaryColor = "#10b981",
  height = 200,
  emptyText = "No data in selected range",
  chartTitle = "",
}) {
  const maxVal = useMemo(() => {
    const vals = data.flatMap((d) => [
      Number(d[valueKey] || 0),
      secondaryKey ? Number(d[secondaryKey] || 0) : 0,
    ]);
    return Math.max(1, ...vals);
  }, [data, valueKey, secondaryKey]);

  if (!data || data.length === 0) {
    return <div style={{ padding: 24, textAlign: "center", color: "var(--text-muted)", fontSize: 13 }}>{emptyText}</div>;
  }

  const w = Math.max(380, data.length * 56);
  const padL = 36;
  const padR = 14;
  const padT = 16;
  const padB = 34;
  const plotW = w - padL - padR;
  const plotH = height - padT - padB;
  const slot = plotW / data.length;

  const svg = (
    <div style={{ width: "100%", overflowX: "auto" }}>
      <svg viewBox={`0 0 ${w} ${height}`} style={{ width: "100%", minWidth: 320, height, display: "block" }}>
        {[0, 0.25, 0.5, 0.75, 1].map((t) => {
          const y = padT + plotH * (1 - t);
          const tick = Math.round(maxVal * t);
          return (
            <g key={t}>
              <line x1={padL} y1={y} x2={w - padR} y2={y} stroke="#e2e8f0" strokeDasharray="3,3" />
              <text x={padL - 6} y={y + 4} textAnchor="end" fontSize="10" fill="#64748b">
                {tick}
              </text>
            </g>
          );
        })}

        {data.map((d, i) => {
          const v1 = Number(d[valueKey] || 0);
          const v2 = secondaryKey ? Number(d[secondaryKey] || 0) : 0;
          const cx = padL + (i + 0.5) * slot;
          const bw = secondaryKey ? Math.min(18, slot * 0.34) : Math.min(28, slot * 0.52);
          const h1 = (v1 / maxVal) * plotH;
          const h2 = (v2 / maxVal) * plotH;
          return (
            <g key={`${d[labelKey]}-${i}`}>
              <rect
                x={secondaryKey ? cx - bw - 1 : cx - bw / 2}
                y={padT + plotH - h1}
                width={bw}
                height={Math.max(0, h1)}
                rx={4}
                fill={color}
              >
                <title>{`${d[labelKey]}: ${v1}`}</title>
              </rect>
              {secondaryKey && (
                <rect
                  x={cx + 1}
                  y={padT + plotH - h2}
                  width={bw}
                  height={Math.max(0, h2)}
                  rx={4}
                  fill={secondaryColor}
                >
                  <title>{`${d[labelKey]} (${secondaryKey}): ${v2}`}</title>
                </rect>
              )}
              <text x={cx} y={height - 12} textAnchor="middle" fontSize="10" fill="#475569">
                {String(d[labelKey] || "").slice(0, 10)}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );

  return chartTitle ? <DownloadableChartBox title={chartTitle}>{svg}</DownloadableChartBox> : svg;
}

export function AreaLineChart({
  data = [],
  labelKey = "label",
  valueKey = "cumulative_xp",
  color = "#8b5cf6",
  height = 200,
  emptyText = "No XP history yet",
  chartTitle = "",
}) {
  const sampled = useMemo(() => {
    if (!data || data.length <= 32) return data || [];
    const step = Math.ceil(data.length / 32);
    return data.filter((_, i) => i % step === 0 || i === data.length - 1);
  }, [data]);

  if (!sampled.length) {
    return <div style={{ padding: 24, textAlign: "center", color: "var(--text-muted)", fontSize: 13 }}>{emptyText}</div>;
  }

  const maxVal = Math.max(1, ...sampled.map((d) => Number(d[valueKey] || 0)));
  const w = 560;
  const padL = 40;
  const padR = 16;
  const padT = 16;
  const padB = 32;
  const plotW = w - padL - padR;
  const plotH = height - padT - padB;

  const pts = sampled.map((d, i) => {
    const x = padL + (sampled.length === 1 ? plotW / 2 : (i / (sampled.length - 1)) * plotW);
    const y = padT + plotH - (Number(d[valueKey] || 0) / maxVal) * plotH;
    return { x, y, raw: d };
  });

  const lineD = pts.map((p, i) => `${i === 0 ? "M" : "L"} ${p.x.toFixed(1)} ${p.y.toFixed(1)}`).join(" ");
  const areaD = `${lineD} L ${pts[pts.length - 1].x.toFixed(1)} ${(padT + plotH).toFixed(1)} L ${pts[0].x.toFixed(1)} ${(padT + plotH).toFixed(1)} Z`;

  const svg = (
    <div style={{ width: "100%", overflowX: "auto" }}>
      <svg viewBox={`0 0 ${w} ${height}`} style={{ width: "100%", minWidth: 320, height, display: "block" }}>
        {[0, 0.5, 1].map((t) => {
          const y = padT + plotH * (1 - t);
          return (
            <g key={t}>
              <line x1={padL} y1={y} x2={w - padR} y2={y} stroke="#e2e8f0" strokeDasharray="3,3" />
              <text x={padL - 6} y={y + 4} textAnchor="end" fontSize="10" fill="#64748b">
                {Math.round(maxVal * t)}
              </text>
            </g>
          );
        })}
        <path d={areaD} fill={color} fillOpacity="0.14" />
        <path d={lineD} fill="none" stroke={color} strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
        {pts.map((p, idx) => (
          <g key={idx}>
            <circle cx={p.x} cy={p.y} r="3" fill={color}>
              <title>{`${p.raw[labelKey]}: ${p.raw[valueKey]}`}</title>
            </circle>
            {(idx === 0 || idx === pts.length - 1 || idx % Math.max(1, Math.floor(pts.length / 5)) === 0) && (
              <text x={p.x} y={height - 10} textAnchor="middle" fontSize="10" fill="#475569">
                {String(p.raw[labelKey] || "").slice(0, 8)}
              </text>
            )}
          </g>
        ))}
      </svg>
    </div>
  );

  return chartTitle ? <DownloadableChartBox title={chartTitle}>{svg}</DownloadableChartBox> : svg;
}

const HEAT_COLORS = ["#f1f5f9", "#c7d2fe", "#818cf8", "#4f46e5", "#312e81"];

export function ActivityHeatmap({ data = [] }) {
  if (!data || data.length === 0) {
    return <div style={{ padding: 16, textAlign: "center", color: "var(--text-muted)", fontSize: 13 }}>No activity yet.</div>;
  }

  return (
    <div>
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fill, minmax(14px, 1fr))",
          gap: 4,
          maxWidth: 680,
        }}
      >
        {data.map((d) => (
          <div
            key={d.date}
            title={`${d.date}: ${d.submissions} submission(s), ${d.accepted} accepted`}
            style={{
              width: "100%",
              aspectRatio: "1 / 1",
              borderRadius: 3,
              backgroundColor: HEAT_COLORS[Math.min(4, Math.max(0, d.level || 0))],
              border: "1px solid rgba(15,23,42,0.06)",
            }}
          />
        ))}
      </div>
      <div style={{ display: "flex", alignItems: "center", gap: 6, marginTop: 10, fontSize: 11, color: "var(--text-muted)" }}>
        <span>Less</span>
        {HEAT_COLORS.map((c, idx) => (
          <span key={idx} style={{ width: 12, height: 12, borderRadius: 2, backgroundColor: c, display: "inline-block", border: "1px solid rgba(15,23,42,0.08)" }} />
        ))}
        <span>More</span>
      </div>
    </div>
  );
}

const STATUS_COLORS = {
  Accepted: "#10b981",
  "Wrong Answer": "#ef4444",
  "Time Limit Exceeded": "#f59e0b",
  "Runtime Error": "#f97316",
  "Compilation Error": "#8b5cf6",
  "Pending Evaluation": "#64748b",
  Running: "#0ea5e9",
};

export function SubmissionBreakdownBar({ items = [] }) {
  const total = items.reduce((acc, it) => acc + Number(it.count || 0), 0);
  if (!total) {
    return <div style={{ padding: 16, textAlign: "center", color: "var(--text-muted)", fontSize: 13 }}>No submissions in range.</div>;
  }

  return (
    <div>
      <div style={{ display: "flex", height: 16, borderRadius: 8, overflow: "hidden", background: "#f1f5f9", marginBottom: 12 }}>
        {items.map((it) => {
          const pct = (it.count / total) * 100;
          return (
            <div
              key={it.status}
              title={`${it.status}: ${it.count} (${pct.toFixed(1)}%)`}
              style={{
                width: `${pct}%`,
                backgroundColor: STATUS_COLORS[it.status] || "#6366f1",
              }}
            />
          );
        })}
      </div>
      <div style={{ display: "flex", flexWrap: "wrap", gap: 12, fontSize: 12 }}>
        {items.map((it) => (
          <div key={it.status} style={{ display: "flex", alignItems: "center", gap: 6 }}>
            <span style={{ width: 10, height: 10, borderRadius: 3, backgroundColor: STATUS_COLORS[it.status] || "#6366f1", display: "inline-block" }} />
            <span style={{ fontWeight: 600 }}>{it.status}</span>
            <span style={{ color: "var(--text-muted)" }}>
              {it.count} ({Math.round((it.count / total) * 100)}%)
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}
