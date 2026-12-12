/**
 * Client-side SVG -> PNG (2x high-res), SVG (vector), and PDF (printable) chart export helpers.
 */

function slugify(text) {
  return (text || "chart").toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "") || "chart";
}

function serializeSvgWithTitle(svgEl, title) {
  const clone = svgEl.cloneNode(true);
  clone.setAttribute("xmlns", "http://www.w3.org/2000/svg");
  const vb = (clone.getAttribute("viewBox") || "0 0 600 220").split(/\s+/).map(Number);
  const w = vb[2] || 600;
  const h = (vb[3] || 220) + 32;
  clone.setAttribute("viewBox", `0 0 ${w} ${h}`);
  clone.setAttribute("width", String(w));
  clone.setAttribute("height", String(h));

  const inner = clone.innerHTML;
  clone.innerHTML =
    `<rect x="0" y="0" width="${w}" height="${h}" fill="#ffffff" />` +
    `<text x="16" y="20" font-family="sans-serif" font-size="13" font-weight="700" fill="#0f172a">${title.replace(/&/g, "&amp;").replace(/</g, "&lt;")}</text>` +
    `<g transform="translate(0, 28)">${inner}</g>`;
  return { svgStr: new XMLSerializer().serializeToString(clone), width: w, height: h };
}

function triggerBlobDownload(blob, filename) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

export function downloadSvgElement(svgEl, title, fmt) {
  if (!svgEl) return;
  const { svgStr, width, height } = serializeSvgWithTitle(svgEl, title);
  const base = `codeclan_${slugify(title)}`;

  if (fmt === "svg") {
    triggerBlobDownload(new Blob([svgStr], { type: "image/svg+xml;charset=utf-8" }), `${base}.svg`);
    return;
  }

  const svgBlob = new Blob([svgStr], { type: "image/svg+xml;charset=utf-8" });
  const url = URL.createObjectURL(svgBlob);
  const img = new Image();
  img.onload = () => {
    const scale = 2;
    const canvas = document.createElement("canvas");
    canvas.width = width * scale;
    canvas.height = height * scale;
    const ctx = canvas.getContext("2d");
    ctx.scale(scale, scale);
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, width, height);
    ctx.drawImage(img, 0, 0, width, height);
    URL.revokeObjectURL(url);

    if (fmt === "png") {
      canvas.toBlob((blob) => {
        if (blob) triggerBlobDownload(blob, `${base}.png`);
      }, "image/png");
    } else if (fmt === "pdf") {
      const dataUrl = canvas.toDataURL("image/png");
      const win = window.open("", "_blank", "width=900,height=600");
      if (win) {
        win.document.write(
          `<!doctype html><html><head><title>${title}</title><style>body{margin:24px;font-family:sans-serif;text-align:center}img{max-width:100%;height:auto;border:1px solid #e2e8f0;border-radius:6px}</style></head><body><img src="${dataUrl}" /><script>window.onload=function(){window.print();}</script></body></html>`
        );
        win.document.close();
      }
    }
  };
  img.src = url;
}

export function downloadAllVisibleCharts(rootEl) {
  if (!rootEl) return 0;
  const boxes = rootEl.querySelectorAll("[data-chart-title]");
  let count = 0;
  boxes.forEach((box, idx) => {
    const svg = box.querySelector("svg");
    const title = box.getAttribute("data-chart-title") || `chart_${idx + 1}`;
    if (svg) {
      count += 1;
      setTimeout(() => downloadSvgElement(svg, title, "png"), idx * 220);
    }
  });
  return count;
}
