/* Shared presentational & design-system components used across CodeClan. */
import { isValidElement, useEffect, useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  Archive,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Loader2,
  RefreshCw,
  Search,
  Trash2,
  X,
} from "lucide-react";

function renderIcon(iconProp, size = 20) {
  if (!iconProp) return null;
  if (isValidElement(iconProp)) return iconProp;
  const IconComp = iconProp;
  return <IconComp size={size} />;
}

export function StatCard({ icon, label, value, hint, sub, color = "var(--primary)", onClick }) {
  const caption = hint || sub;
  return (
    <div
      className={`stat-card ${onClick ? "clickable" : ""}`}
      onClick={onClick}
      role={onClick ? "button" : undefined}
      tabIndex={onClick ? 0 : undefined}
      onKeyDown={
        onClick
          ? (e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                onClick();
              }
            }
          : undefined
      }
    >
      <div className="stat-icon" style={{ color, backgroundColor: `color-mix(in srgb, ${color} 12%, white)` }}>
        {renderIcon(icon, 20)}
      </div>
      <div style={{ minWidth: 0 }}>
        <div className="stat-label">{label}</div>
        <div className="stat-value" style={{ color }}>
          {value}
        </div>
        {caption && <div className="stat-hint">{caption}</div>}
      </div>
    </div>
  );
}

export function ToolCard({ icon, title, description, color = "var(--primary)", onClick, badge }) {
  return (
    <button type="button" className="tool-card" onClick={onClick} disabled={!onClick}>
      <div className="tool-icon" style={{ color, backgroundColor: `color-mix(in srgb, ${color} 12%, white)` }}>
        {renderIcon(icon, 22)}
      </div>
      <div style={{ flex: 1, minWidth: 0, textAlign: "left" }}>
        <div className="tool-title">
          {title}
          {badge && <span className="tool-badge">{badge}</span>}
        </div>
        <div className="tool-desc">{description}</div>
      </div>
      {onClick && <ChevronRight size={18} color="var(--text-light)" />}
    </button>
  );
}

export function SectionCard({ title, subtitle, action, children, className = "" }) {
  return (
    <div className={`card ${className}`.trim()}>
      {(title || action) && (
        <div className="section-head">
          <div>
            {title && <h3>{title}</h3>}
            {subtitle && (
              <p style={{ fontSize: 12.5, color: "var(--text-muted)", margin: "2px 0 0" }}>{subtitle}</p>
            )}
          </div>
          {action}
        </div>
      )}
      {children}
    </div>
  );
}

export function PageHeader({ title, description, icon, actions, breadcrumbs = [] }) {
  return (
    <div className="page-header">
      <div className="page-header-text">
        {breadcrumbs.length > 0 && (
          <nav className="page-breadcrumbs" aria-label="Breadcrumb">
            {breadcrumbs.map((crumb, idx) => (
              <span key={`${crumb.label}-${idx}`} style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                {idx > 0 && <ChevronRight size={12} />}
                {crumb.onClick ? (
                  <button type="button" onClick={crumb.onClick}>
                    {crumb.label}
                  </button>
                ) : (
                  <span>{crumb.label}</span>
                )}
              </span>
            ))}
          </nav>
        )}
        <h2 className="page-header-title">
          {icon && <span style={{ color: "var(--primary)", display: "inline-flex" }}>{renderIcon(icon, 22)}</span>}
          <span>{title}</span>
        </h2>
        {description && <p className="page-header-desc">{description}</p>}
      </div>
      {actions && <div className="page-header-actions">{actions}</div>}
    </div>
  );
}

export function StatusBadge({ status }) {
  const isAccepted =
    status === "Accepted" || status === "Evaluated" || status === "Completed" || status === "success" || status === "ok";
  const isSubmitted = status === "Submitted";
  const isPending =
    status === "Pending Evaluation" ||
    status === "Running" ||
    status === "In Progress" ||
    status === "Pending" ||
    status === "Not Started";
  if (isSubmitted) {
    return (
      <span
        className="badge"
        style={{
          backgroundColor: "#dbeafe",
          color: "#1e40af",
          border: "1px solid #93c5fd",
          fontWeight: 600,
        }}
      >
        {status}
      </span>
    );
  }
  const cls = isAccepted ? "badge-status-accepted" : isPending ? "badge-status-pending" : "badge-hard";
  return <span className={`badge ${cls}`}>{status}</span>;
}

export function AssignmentStatusBadge({ status }) {
  const s = status || "Pending";
  let bg = "#f1f5f9";
  let fg = "#475569";
  let border = "#cbd5e1";

  if (s === "Evaluated") {
    bg = "#dcfce7";
    fg = "#166534";
    border = "#86efac";
  } else if (s === "Submitted") {
    bg = "#dbeafe";
    fg = "#1e40af";
    border = "#93c5fd";
  } else if (s === "In Progress") {
    bg = "#fef3c7";
    fg = "#92400e";
    border = "#fcd34d";
  } else if (s === "Late" || s === "Late Submission") {
    bg = "#fee2e2";
    fg = "#991b1b";
    border = "#fca5a5";
  } else if (s === "Pending" || s === "Not Started") {
    bg = "#fff7ed";
    fg = "#9a3412";
    border = "#fed7aa";
  }

  return (
    <span
      className="badge"
      style={{
        backgroundColor: bg,
        color: fg,
        border: `1px solid ${border}`,
        fontWeight: 700,
        fontSize: 11,
        padding: "3px 9px",
        borderRadius: 6,
        whiteSpace: "nowrap",
        display: "inline-flex",
        alignItems: "center",
        gap: 4,
      }}
    >
      {s}
    </span>
  );
}

export function LoadingSpinner({ label = "Loading…", inline = false, size = 18 }) {
  if (inline) {
    return (
      <span style={{ display: "inline-flex", alignItems: "center", gap: 6, color: "var(--text-muted)", fontSize: 13 }}>
        <Loader2 size={size} className="spin-icon" aria-hidden="true" />
        {label && <span>{label}</span>}
      </span>
    );
  }
  return (
    <div className="loading-state" role="status" aria-live="polite">
      <Loader2 size={size} className="spin-icon" aria-hidden="true" />
      <span>{label}</span>
    </div>
  );
}

export function EmptyState({ children, icon, title, description, action }) {
  if (!icon && !title && !description && !action) {
    return <p className="empty-state">{children}</p>;
  }
  return (
    <div className="empty-state-box">
      {icon && <div style={{ color: "var(--text-light)" }}>{renderIcon(icon, 28)}</div>}
      {title && <h4>{title}</h4>}
      {description && <p>{description}</p>}
      {children && <p>{children}</p>}
      {action && <div style={{ marginTop: 6 }}>{action}</div>}
    </div>
  );
}

export function ErrorState({ message, onRetry, onDismiss }) {
  if (!message) return null;
  return (
    <div className="alert-banner error" role="alert">
      <div className="alert-banner-content">
        <AlertCircle size={18} style={{ flexShrink: 0, marginTop: 1 }} />
        <span>{message}</span>
      </div>
      <div style={{ display: "flex", gap: 6, flexShrink: 0 }}>
        {onRetry && (
          <button type="button" className="btn btn-outline btn-sm" onClick={onRetry}>
            <RefreshCw size={13} /> Retry
          </button>
        )}
        {onDismiss && (
          <button type="button" className="btn btn-outline btn-sm" onClick={onDismiss} aria-label="Dismiss error">
            <X size={13} />
          </button>
        )}
      </div>
    </div>
  );
}

export function SuccessNotification({ message, onDismiss }) {
  if (!message) return null;
  return (
    <div className="alert-banner success" role="status" aria-live="polite">
      <div className="alert-banner-content">
        <CheckCircle2 size={18} style={{ flexShrink: 0, marginTop: 1 }} />
        <span>{message}</span>
      </div>
      {onDismiss && (
        <button type="button" className="btn btn-outline btn-sm" onClick={onDismiss} aria-label="Dismiss notice">
          <X size={13} />
        </button>
      )}
    </div>
  );
}

export function SearchBar({ value, onChange, placeholder = "Search…", ariaLabel = "Search", width = 240 }) {
  return (
    <div className="search-input-wrap">
      <Search size={14} className="search-icon" aria-hidden="true" />
      <input
        type="search"
        className="form-input"
        style={{ width }}
        placeholder={placeholder}
        aria-label={ariaLabel}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    </div>
  );
}

export function FilterDropdown({ label, value, onChange, options = [], placeholder = "All", id }) {
  const selectId = id || (label ? `filter-${label.toLowerCase().replace(/\s+/g, "-")}` : undefined);
  return (
    <div className="filter-dropdown-wrap">
      {label && <label htmlFor={selectId}>{label}</label>}
      <select
        id={selectId}
        className="form-select"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        aria-label={label || placeholder}
      >
        {placeholder !== null && <option value="">{placeholder}</option>}
        {options.map((opt) => {
          const val = typeof opt === "object" ? opt.value : opt;
          const lbl = typeof opt === "object" ? opt.label : opt;
          return (
            <option key={String(val)} value={val}>
              {lbl}
            </option>
          );
        })}
      </select>
    </div>
  );
}

export function Pagination({ page, totalPages, totalItems, pageSize, onPageChange }) {
  if (totalPages <= 1 && (totalItems === undefined || totalItems <= (pageSize || 25))) return null;
  const start = totalItems ? (page - 1) * pageSize + 1 : 0;
  const end = totalItems ? Math.min(page * pageSize, totalItems) : 0;
  return (
    <div className="pagination-bar" role="navigation" aria-label="Pagination">
      <div>
        {totalItems !== undefined ? (
          <span>
            Showing <strong>{start}</strong>–<strong>{end}</strong> of <strong>{totalItems}</strong>
          </span>
        ) : (
          <span>
            Page <strong>{page}</strong> of <strong>{totalPages}</strong>
          </span>
        )}
      </div>
      <div className="pagination-controls">
        <button
          type="button"
          className="btn btn-outline btn-sm"
          onClick={() => onPageChange(Math.max(1, page - 1))}
          disabled={page <= 1}
          aria-label="Previous page"
        >
          <ChevronLeft size={14} /> Prev
        </button>
        <span style={{ fontSize: 12.5, fontWeight: 600 }}>
          {page} / {totalPages}
        </span>
        <button
          type="button"
          className="btn btn-outline btn-sm"
          onClick={() => onPageChange(Math.min(totalPages, page + 1))}
          disabled={page >= totalPages}
          aria-label="Next page"
        >
          Next <ChevronRight size={14} />
        </button>
      </div>
    </div>
  );
}

export function DataTable({
  columns = [],
  rows = [],
  rowKey = (r, i) => r.id ?? i,
  emptyMessage = "No records found.",
  loading = false,
  maxHeight = null,
}) {
  if (loading) return <LoadingSpinner label="Loading records…" />;
  if (!rows || rows.length === 0) return <EmptyState>{emptyMessage}</EmptyState>;
  return (
    <div className="table-container" style={maxHeight ? { maxHeight, overflowY: "auto" } : undefined}>
      <table className="clan-table">
        <thead>
          <tr>
            {columns.map((col) => (
              <th key={col.key} style={col.headerStyle}>
                {col.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, idx) => (
            <tr key={typeof rowKey === "function" ? rowKey(row, idx) : row[rowKey] ?? idx}>
              {columns.map((col) => (
                <td key={col.key} style={col.cellStyle}>
                  {col.render ? col.render(row, idx) : row[col.key] ?? "—"}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Modal({ title, icon, onClose, children, footer, maxWidth = 560, disableClose = false }) {
  useEffect(() => {
    const onKeyDown = (e) => {
      if (e.key === "Escape" && !disableClose) {
        onClose?.();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose, disableClose]);

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label={typeof title === "string" ? title : "Dialog"}
      onClick={() => {
        if (!disableClose) onClose?.();
      }}
    >
      <div className="modal-card" style={{ maxWidth }} onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <h3>
            {icon && renderIcon(icon, 18)}
            <span>{title}</span>
          </h3>
          <button
            type="button"
            className="btn btn-outline btn-sm"
            onClick={onClose}
            disabled={disableClose}
            aria-label="Close modal"
          >
            <X size={14} />
          </button>
        </div>
        <div className="modal-body">{children}</div>
        {footer && <div className="modal-footer">{footer}</div>}
      </div>
    </div>
  );
}

export function ConfirmationModal({
  title,
  description,
  details,
  confirmLabel = "Confirm",
  cancelLabel = "Cancel",
  variant = "primary", // "primary" | "danger" | "warning"
  loading = false,
  onConfirm,
  onCancel,
}) {
  const btnClass =
    variant === "danger" ? "btn btn-danger" : variant === "warning" ? "btn btn-warning" : "btn btn-primary";
  const icon =
    variant === "danger" ? (
      <AlertTriangle size={18} color="#dc2626" />
    ) : variant === "warning" ? (
      <AlertTriangle size={18} color="#d97706" />
    ) : null;

  return (
    <Modal
      title={title}
      icon={icon}
      onClose={onCancel}
      disableClose={loading}
      maxWidth={480}
      footer={
        <>
          <button type="button" className="btn btn-outline" onClick={onCancel} disabled={loading}>
            {cancelLabel}
          </button>
          <button type="button" className={btnClass} onClick={onConfirm} disabled={loading}>
            {loading ? "Processing…" : confirmLabel}
          </button>
        </>
      }
    >
      {description && <p style={{ fontSize: 13.5, color: "var(--text-main)", margin: 0 }}>{description}</p>}
      {details}
    </Modal>
  );
}

export function DeleteConfirmationModal({
  title = "Confirm Permanent Deletion",
  description,
  impactItems = [],
  expectedPhrase = "",
  confirmLabel = "Permanently Delete",
  loading = false,
  error = null,
  onConfirm,
  onCancel,
}) {
  const [typed, setTyped] = useState("");
  const canConfirm = !loading && (!expectedPhrase || typed.trim() === expectedPhrase.trim());

  return (
    <Modal
      title={title}
      icon={<Trash2 size={18} color="#dc2626" />}
      onClose={onCancel}
      disableClose={loading}
      maxWidth={520}
      footer={
        <>
          <button type="button" className="btn btn-outline" onClick={onCancel} disabled={loading}>
            Cancel
          </button>
          <button
            type="button"
            className="btn btn-danger"
            onClick={() => onConfirm?.(typed.trim())}
            disabled={!canConfirm}
          >
            <Trash2 size={14} /> {loading ? "Deleting…" : confirmLabel}
          </button>
        </>
      }
    >
      {description && <p style={{ fontSize: 13.5, color: "#7f1d1d", margin: 0 }}>{description}</p>}
      {impactItems.length > 0 && (
        <div
          style={{
            padding: 12,
            borderRadius: 8,
            background: "#fef2f2",
            border: "1px solid #fecaca",
            display: "grid",
            gridTemplateColumns: "1fr 1fr",
            gap: 8,
            fontSize: 13,
          }}
        >
          {impactItems.map((it) => (
            <div key={it.label}>
              {it.label}: <strong>{it.value}</strong>
            </div>
          ))}
        </div>
      )}
      {expectedPhrase && (
        <div>
          <label className="form-label" style={{ display: "block", marginBottom: 6 }}>
            Type <code>{expectedPhrase}</code> to confirm
          </label>
          <input
            className="form-input"
            style={{ width: "100%", fontFamily: "var(--font-mono)" }}
            value={typed}
            onChange={(e) => setTyped(e.target.value)}
            placeholder={expectedPhrase}
            autoComplete="off"
          />
        </div>
      )}
      {error && <ErrorState message={error} />}
    </Modal>
  );
}

export function ArchiveConfirmationModal({
  title = "Archive Record",
  description = "Archiving hides this item from active lists while preserving all student submissions, marks, and academic history.",
  impactItems = [],
  confirmLabel = "Archive",
  loading = false,
  error = null,
  onConfirm,
  onCancel,
}) {
  return (
    <Modal
      title={title}
      icon={<Archive size={18} color="#d97706" />}
      onClose={onCancel}
      disableClose={loading}
      maxWidth={500}
      footer={
        <>
          <button type="button" className="btn btn-outline" onClick={onCancel} disabled={loading}>
            Cancel
          </button>
          <button type="button" className="btn btn-warning" onClick={onConfirm} disabled={loading}>
            <Archive size={14} /> {loading ? "Archiving…" : confirmLabel}
          </button>
        </>
      }
    >
      {description && <p style={{ fontSize: 13.5, color: "var(--text-main)", margin: 0 }}>{description}</p>}
      {impactItems.length > 0 && (
        <div
          style={{
            padding: 12,
            borderRadius: 8,
            background: "#fffbeb",
            border: "1px solid #fde68a",
            display: "grid",
            gridTemplateColumns: "1fr 1fr",
            gap: 8,
            fontSize: 13,
          }}
        >
          {impactItems.map((it) => (
            <div key={it.label}>
              {it.label}: <strong>{it.value}</strong>
            </div>
          ))}
        </div>
      )}
      {error && <ErrorState message={error} />}
    </Modal>
  );
}

export function EditModal({
  title,
  icon,
  children,
  onClose,
  onSubmit,
  saving = false,
  saveLabel = "Save Changes",
  error = null,
  maxWidth = 640,
}) {
  return (
    <Modal title={title} icon={icon} onClose={onClose} disableClose={saving} maxWidth={maxWidth}>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          onSubmit?.(e);
        }}
        style={{ display: "flex", flexDirection: "column", gap: 14 }}
      >
        {error && <ErrorState message={error} />}
        {children}
        <div className="modal-footer" style={{ paddingBottom: 0 }}>
          <button type="button" className="btn btn-outline" onClick={onClose} disabled={saving}>
            Cancel
          </button>
          <button type="submit" className="btn btn-primary" disabled={saving}>
            {saving ? "Saving…" : saveLabel}
          </button>
        </div>
      </form>
    </Modal>
  );
}
