"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Banknote,
  Barcode,
  Calculator,
  CalendarDays,
  Check,
  Code2,
  Download,
  FileText,
  Film,
  Filter,
  GitCompare,
  Globe,
  Hash,
  Image as ImageIcon,
  List,
  Loader2,
  Music,
  Percent,
  QrCode,
  Ruler,
  Scissors,
  Search,
  ShieldCheck,
  Sparkles,
  Upload,
  X,
} from "lucide-react";

import { ApiError, api, type ToolkitInput, type ToolkitTool } from "@/lib/api";

type Catalog = {
  phase: number;
  name: string;
  count: number;
  categories: { id: string; count: number }[];
  tools: ToolkitTool[];
  note: string;
};

type OutputFile = {
  filename: string;
  mime_type: string;
  size_bytes: number;
  data_base64: string;
};

const CATEGORY_LABELS: Record<string, string> = {
  all: "All tools",
  text: "Text",
  utilities: "Utilities",
  media: "Media",
};

const CATEGORY_ICONS: Record<string, typeof FileText> = {
  text: FileText,
  utilities: Calculator,
  media: Film,
};

const TOOL_ICONS: Record<string, typeof FileText> = {
  sparkles: Sparkles,
  hash: Hash,
  list: List,
  search: Search,
  filter: Filter,
  filetext: FileText,
  compare: GitCompare,
  code: Code2,
  ruler: Ruler,
  percent: Percent,
  calendar: CalendarDays,
  globe: Globe,
  calculator: Calculator,
  qr: QrCode,
  barcode: Barcode,
  banknote: Banknote,
  music: Music,
  film: Film,
  scissors: Scissors,
  image: ImageIcon,
};

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function decodeBase64(value: string): Uint8Array {
  const binary = atob(value);
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index);
  return bytes;
}

function defaultValues(tool: ToolkitTool): Record<string, string> {
  const values: Record<string, string> = {};
  for (const input of tool.inputs || []) {
    if (input.type === "file") continue;
    values[input.key] = input.default === undefined ? "" : String(input.default);
  }
  return values;
}

export function EverydayHub() {
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("all");
  const [activeTool, setActiveTool] = useState<ToolkitTool | null>(null);
  const [values, setValues] = useState<Record<string, string>>({});
  const [file, setFile] = useState<File | null>(null);
  const [fileDragging, setFileDragging] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [outputs, setOutputs] = useState<OutputFile[]>([]);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const load = useCallback(async () => {
    try {
      setLoadError(null);
      setCatalog(await api.everydayHub());
    } catch (cause) {
      setLoadError(cause instanceof ApiError ? cause.message : "Could not load the everyday tools.");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const categoryCounts = useMemo(() => {
    const counts: Record<string, number> = { all: catalog?.tools.length ?? 0 };
    for (const item of catalog?.categories ?? []) counts[item.id] = item.count;
    return counts;
  }, [catalog]);

  const visibleTools = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return (catalog?.tools ?? []).filter((tool) => {
      if (category !== "all" && tool.category !== category) return false;
      if (!needle) return true;
      return `${tool.name} ${tool.description} ${tool.id}`.toLowerCase().includes(needle);
    });
  }, [catalog, category, query]);

  const openTool = (tool: ToolkitTool) => {
    setActiveTool(tool);
    setValues(defaultValues(tool));
    setFile(null);
    setOutputs([]);
    setError(null);
    setFileDragging(false);
  };

  const closeTool = () => {
    if (busy) return;
    setActiveTool(null);
    setFile(null);
    setOutputs([]);
    setError(null);
  };

  const acceptFile = (incoming: FileList | File[]) => {
    const next = Array.from(incoming);
    if (next.length === 0) return;
    setFile(next[0]);
    setOutputs([]);
    setError(null);
  };

  const run = async () => {
    if (!activeTool) return;
    const fileInput = activeTool.inputs.find((input) => input.type === "file");
    if (fileInput && !file) {
      setError("Choose a file first.");
      return;
    }
    setBusy(true);
    setError(null);
    setOutputs([]);
    try {
      const payloadOptions: Record<string, unknown> = {};
      for (const input of activeTool.inputs || []) {
        if (input.type === "file") continue;
        const raw = values[input.key];
        if (raw !== undefined && raw !== "") payloadOptions[input.key] = raw;
      }
      const result = await api.runEverydayTool(activeTool.id, file ? [file] : [], payloadOptions);
      setOutputs(result.outputs);
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "The tool failed.");
    } finally {
      setBusy(false);
    }
  };

  const downloadOutput = (output: OutputFile) => {
    const bytes = decodeBase64(output.data_base64);
    const blob = new Blob([bytes], { type: output.mime_type || "application/octet-stream" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = output.filename || "download";
    link.rel = "noopener";
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1500);
  };

  const downloadAll = () => {
    outputs.forEach((output, index) => {
      window.setTimeout(() => downloadOutput(output), index * 220);
    });
  };

  const previewFor = (output: OutputFile): { type: "image" | "text" | "audio" | "video" | "none"; value: string } => {
    try {
      if (output.mime_type.startsWith("image/") && output.size_bytes <= 4 * 1024 * 1024) {
        return { type: "image", value: `data:${output.mime_type};base64,${output.data_base64}` };
      }
      if (output.mime_type.startsWith("audio/") && output.size_bytes <= 20 * 1024 * 1024) {
        return { type: "audio", value: `data:${output.mime_type};base64,${output.data_base64}` };
      }
      if (output.mime_type.startsWith("video/") && output.size_bytes <= 20 * 1024 * 1024) {
        return { type: "video", value: `data:${output.mime_type};base64,${output.data_base64}` };
      }
      if (
        output.mime_type.startsWith("text/") ||
        ["application/json", "application/xml", "application/sql", "application/yaml"].includes(output.mime_type)
      ) {
        const text = new TextDecoder().decode(decodeBase64(output.data_base64).slice(0, 4000));
        return { type: "text", value: text };
      }
    } catch {
      return { type: "none", value: "" };
    }
    return { type: "none", value: "" };
  };

  const setFieldValue = (key: string, value: string) => {
    setValues((current) => {
      const next = { ...current, [key]: value };
      for (const input of activeTool?.inputs || []) {
        if (input.choices_by && input.choices_by_source === key) {
          const options = input.choices_by[value] || [];
          if (!options.includes(next[input.key] ?? "")) next[input.key] = options[0] ?? "";
        }
      }
      return next;
    });
  };

  const renderInput = (input: ToolkitInput) => {
    const wide = input.type === "textarea" || input.type === "file";
    if (input.type === "file") {
      return (
        <div key={input.key} className="sm:col-span-2">
          <p className="text-xs font-semibold text-secondary">{input.label}</p>
          <div
            onDragOver={(event) => {
              event.preventDefault();
              setFileDragging(true);
            }}
            onDragLeave={() => setFileDragging(false)}
            onDrop={(event) => {
              event.preventDefault();
              setFileDragging(false);
              acceptFile(event.dataTransfer.files);
            }}
            className={`mt-1 flex flex-col items-center justify-center gap-2 rounded-2xl border-2 border-dashed p-5 text-center transition ${
              fileDragging
                ? "border-[var(--accent)] bg-[var(--accent-subtle)]"
                : "border-[var(--border-subtle)] bg-[var(--bg-canvas)]"
            }`}
          >
            <span className="inline-flex h-9 w-9 items-center justify-center rounded-full bg-[var(--accent)] text-white">
              <Upload size={17} />
            </span>
            {file ? (
              <div className="flex items-center gap-2 text-xs">
                <span className="font-semibold text-primary">{file.name}</span>
                <span className="text-tertiary">{formatBytes(file.size)}</span>
                <button
                  type="button"
                  className="rounded-full p-1 text-tertiary hover:text-[var(--danger)]"
                  onClick={() => {
                    setFile(null);
                    setOutputs([]);
                  }}
                  aria-label={`Remove ${file.name}`}
                >
                  <X size={14} />
                </button>
              </div>
            ) : (
              <p className="text-xs text-secondary">Drop a file here, or choose a file</p>
            )}
            <input
              ref={fileInputRef}
              type="file"
              className="hidden"
              accept={input.accept === "*/*" ? undefined : input.accept}
              onChange={(event) => {
                if (event.target.files) acceptFile(event.target.files);
                event.target.value = "";
              }}
            />
            <button type="button" className="btn-primary !py-1.5 text-xs" onClick={() => fileInputRef.current?.click()}>
              {file ? "Choose another file" : "Choose file"}
            </button>
          </div>
          {input.help ? <p className="mt-1 text-[10px] text-tertiary">{input.help}</p> : null}
        </div>
      );
    }
    return (
      <div key={input.key} className={wide ? "sm:col-span-2" : "min-w-0"}>
        <label className="block text-xs font-semibold text-secondary">
          {input.label}
          {input.type === "select" ? (
            <select
              className="input mt-1 w-full"
              value={values[input.key] ?? ""}
              onChange={(event) => setFieldValue(input.key, event.target.value)}
            >
              {(input.choices_by
                ? input.choices_by[values[input.choices_by_source || ""] ?? ""] || []
                : input.choices || []
              ).map((choice) => (
                <option key={choice} value={choice}>
                  {choice}
                </option>
              ))}
            </select>
          ) : input.type === "textarea" ? (
            <textarea
              className="input mt-1 min-h-24 w-full resize-y"
              rows={input.key === "items" || input.key === "terms" ? 4 : 3}
              placeholder={input.placeholder}
              value={values[input.key] ?? ""}
              onChange={(event) => setValues((current) => ({ ...current, [input.key]: event.target.value }))}
            />
          ) : (
            <input
              type={input.type === "number" ? "number" : input.type === "password" ? "password" : "text"}
              className="input mt-1 w-full"
              min={input.min}
              max={input.max}
              placeholder={input.placeholder}
              value={values[input.key] ?? ""}
              onChange={(event) => setValues((current) => ({ ...current, [input.key]: event.target.value }))}
            />
          )}
        </label>
        {input.help ? <p className="mt-1 text-[10px] text-tertiary">{input.help}</p> : null}
      </div>
    );
  };

  return (
    <div className="page-shell space-y-6">
      <section className="relative overflow-hidden rounded-3xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-6 md:p-8">
        <div className="pointer-events-none absolute -right-24 -top-24 h-72 w-72 rounded-full bg-[var(--accent)] opacity-[0.07] blur-3xl" />
        <div className="relative max-w-3xl">
          <div className="flex flex-wrap items-center gap-2 text-[11px] font-semibold uppercase tracking-[0.16em] text-secondary">
            <span className="inline-flex items-center gap-1.5 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-raised)] px-3 py-1">
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
              Phase 3 · Everyday tools
            </span>
            <span className="inline-flex items-center gap-1.5 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-raised)] px-3 py-1">
              {catalog?.count ?? 21} local tools
            </span>
            <span className="inline-flex items-center gap-1.5 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-raised)] px-3 py-1">
              0 bytes uploaded
            </span>
          </div>
          <h1 className="mt-5 text-4xl font-black leading-[1.05] tracking-tight text-primary md:text-5xl">
            Everyday tools{" "}
            <span className="inline-block rounded-xl bg-[#ffd83d] px-2 text-[#111827] shadow-[0_6px_0_#e2b400]">
              hub
            </span>
          </h1>
          <p className="mt-4 max-w-2xl text-sm leading-6 text-secondary">
            Clean text, count words, calculate everyday numbers, convert units and trim, convert or extract audio
            and video locally. Pick a tool, fill the form and download the result. No model is called and nothing is stored.
          </p>
          <div className="mt-5 flex flex-wrap items-center gap-2 text-xs text-secondary">
            <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-500/10 px-3 py-1.5 font-semibold text-emerald-600">
              <ShieldCheck size={14} /> Local processing
            </span>
            <span className="inline-flex items-center gap-1.5 rounded-full bg-[var(--accent-subtle)] px-3 py-1.5 font-semibold text-[var(--accent)]">
              <Sparkles size={14} /> Deterministic output
            </span>
            <span className="inline-flex items-center gap-1.5 rounded-full border border-[var(--border-subtle)] px-3 py-1.5">
              Text · Utilities · Media
            </span>
          </div>
        </div>
      </section>

      {loadError ? (
        <div className="card flex items-center justify-between gap-3 border-[var(--danger)] p-4 text-sm text-[var(--danger)]">
          <span>{loadError}</span>
          <button type="button" className="btn-secondary !py-1.5 text-xs" onClick={() => void load()}>
            Retry
          </button>
        </div>
      ) : null}

      <section className="space-y-4">
        <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
          <div className="relative w-full md:max-w-md">
            <Search size={16} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-tertiary" />
            <input
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              className="input w-full !pl-9"
              placeholder="Search everyday tools..."
              aria-label="Search everyday tools"
            />
          </div>
          <div className="flex flex-wrap gap-2">
            {["all", "text", "utilities", "media"].map((id) => {
              const Icon = id === "all" ? Sparkles : CATEGORY_ICONS[id] ?? FileText;
              return (
                <button
                  key={id}
                  type="button"
                  onClick={() => setCategory(id)}
                  className={
                    category === id
                      ? "btn-primary inline-flex items-center gap-2 !px-3.5 !py-2 text-xs"
                      : "btn-secondary inline-flex items-center gap-2 !px-3.5 !py-2 text-xs"
                  }
                >
                  <Icon size={14} />
                  {CATEGORY_LABELS[id] ?? id}
                  <span className="rounded-full bg-black/10 px-1.5 py-0.5 text-[10px] font-bold">
                    {categoryCounts[id] ?? 0}
                  </span>
                </button>
              );
            })}
          </div>
        </div>

        {!catalog && !loadError ? (
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
            {Array.from({ length: 12 }).map((_, index) => (
              <div key={index} className="card h-36 animate-pulse p-4" />
            ))}
          </div>
        ) : null}

        {catalog && visibleTools.length === 0 ? (
          <div className="card flex flex-col items-center justify-center gap-2 p-10 text-center">
            <Search size={24} className="text-tertiary" />
            <p className="font-semibold text-primary">No tool matches your search.</p>
            <button
              type="button"
              className="btn-secondary !py-1.5 text-xs"
              onClick={() => {
                setQuery("");
                setCategory("all");
              }}
            >
              Show all tools
            </button>
          </div>
        ) : null}

        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {visibleTools.map((tool) => {
            const Icon = TOOL_ICONS[tool.icon || ""] ?? CATEGORY_ICONS[tool.category] ?? FileText;
            return (
              <button
                key={tool.id}
                type="button"
                onClick={() => openTool(tool)}
                className="group flex min-h-36 flex-col items-start gap-2 rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4 text-left transition hover:-translate-y-0.5 hover:border-[var(--border-strong)] hover:shadow-[0_10px_24px_rgba(15,23,42,0.08)]"
              >
                <span className="inline-flex h-9 w-9 items-center justify-center rounded-xl bg-[var(--accent-subtle)] text-[var(--accent)] transition group-hover:bg-[var(--accent)] group-hover:text-white">
                  <Icon size={18} />
                </span>
                <span className="text-sm font-bold leading-snug text-primary">{tool.name}</span>
                <span className="line-clamp-2 text-[11px] leading-5 text-secondary">{tool.description}</span>
                <span className="mt-auto inline-flex items-center gap-1 text-[10px] font-semibold uppercase tracking-wide text-tertiary">
                  {CATEGORY_LABELS[tool.category] ?? tool.category}
                </span>
              </button>
            );
          })}
        </div>
      </section>

      {catalog ? (
        <p className="pb-4 text-[11px] text-tertiary">
          {catalog.note} Tools run through the local API and return results directly to this browser.
        </p>
      ) : null}

      {activeTool ? (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4 backdrop-blur-sm"
          role="dialog"
          aria-modal="true"
          aria-label={`${activeTool.name} tool`}
          onMouseDown={(event) => {
            if (event.target === event.currentTarget) closeTool();
          }}
        >
          <div className="flex max-h-[92vh] w-full max-w-3xl flex-col overflow-hidden rounded-3xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] shadow-2xl">
            <div className="flex items-start justify-between gap-4 border-b border-[var(--border-subtle)] p-5">
              <div>
                <p className="text-[10px] font-bold uppercase tracking-[0.18em] text-tertiary">
                  {CATEGORY_LABELS[activeTool.category] ?? activeTool.category} · local tool
                </p>
                <h2 className="mt-1 text-xl font-black text-primary">{activeTool.name}</h2>
                <p className="mt-1 text-xs leading-5 text-secondary">{activeTool.description}</p>
              </div>
              <button
                type="button"
                onClick={closeTool}
                disabled={busy}
                className="rounded-full border border-[var(--border-subtle)] p-2 text-secondary transition hover:border-[var(--border-strong)] hover:text-primary disabled:opacity-50"
                aria-label="Close tool"
              >
                <X size={16} />
              </button>
            </div>

            <div className="space-y-5 overflow-y-auto p-5">
              <div className="grid gap-3 sm:grid-cols-2">
                {(activeTool.inputs || []).map((input) => renderInput(input))}
              </div>

              {error ? (
                <p className="rounded-xl border border-[color-mix(in_srgb,var(--danger)_40%,transparent)] bg-[var(--danger)]/5 p-3 text-xs font-medium text-[var(--danger)]">
                  {error}
                </p>
              ) : null}

              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  className="btn-primary inline-flex items-center gap-2 text-sm"
                  onClick={() => void run()}
                  disabled={busy}
                >
                  {busy ? <Loader2 size={16} className="animate-spin" /> : <Sparkles size={16} />}
                  {busy ? "Running…" : "Run tool"}
                </button>
                {outputs.length > 0 ? (
                  <button
                    type="button"
                    className="btn-secondary inline-flex items-center gap-2 text-sm"
                    onClick={downloadAll}
                  >
                    <Download size={16} />
                    Download all ({outputs.length})
                  </button>
                ) : null}
                <span className="text-[11px] text-tertiary">Processed locally. Nothing leaves this machine.</span>
              </div>

              {outputs.length > 0 ? (
                <div className="space-y-3">
                  <div className="flex items-center gap-2 text-sm font-bold text-emerald-600">
                    <span className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-emerald-500/15">
                      <Check size={14} />
                    </span>
                    Tool complete
                  </div>
                  {outputs.map((output, index) => {
                    const preview = previewFor(output);
                    return (
                      <div
                        key={`${output.filename}-${index}`}
                        className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-raised)] p-4"
                      >
                        <div className="flex flex-wrap items-start justify-between gap-3">
                          <div className="min-w-0">
                            <p className="truncate text-sm font-bold text-primary">{output.filename}</p>
                            <p className="mt-0.5 text-[11px] text-secondary">
                              {formatBytes(output.size_bytes)} · {output.mime_type || "file"}
                            </p>
                          </div>
                          <button
                            type="button"
                            className="btn-primary inline-flex items-center gap-1.5 !px-3 !py-1.5 text-xs"
                            onClick={() => downloadOutput(output)}
                          >
                            <Download size={13} /> Download
                          </button>
                        </div>
                        {preview.type === "image" ? (
                          <div className="mt-3 overflow-hidden rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-2">
                            {/* eslint-disable-next-line @next/next/no-img-element */}
                            <img
                              src={preview.value}
                              alt={`Preview of ${output.filename}`}
                              className="mx-auto max-h-72 rounded-lg object-contain"
                            />
                          </div>
                        ) : null}
                        {preview.type === "text" ? (
                          <pre className="mt-3 max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3 text-[11px] leading-5 text-secondary">
                            {preview.value}
                          </pre>
                        ) : null}
                        {preview.type === "audio" ? (
                          <audio controls className="mt-3 w-full" src={preview.value} />
                        ) : null}
                        {preview.type === "video" ? (
                          <video
                            controls
                            className="mt-3 max-h-72 w-full rounded-xl border border-[var(--border-subtle)] bg-black"
                            src={preview.value}
                          />
                        ) : null}
                      </div>
                    );
                  })}
                </div>
              ) : null}
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
