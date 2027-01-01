"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Archive,
  Check,
  Download,
  FileJson,
  FileText,
  FileType,
  Files,
  GitCompare,
  Grid3X3,
  Hash,
  Image as ImageIcon,
  Loader2,
  Mail,
  RotateCw,
  ScanText,
  Search,
  ShieldCheck,
  Sparkles,
  Table2,
  Upload,
  X,
} from "lucide-react";

import { ApiError, api, type ConversionHubOption, type ConversionHubTool } from "@/lib/api";

type Catalog = {
  phase: number;
  name: string;
  count: number;
  categories: { id: string; count: number }[];
  tools: ConversionHubTool[];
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
  pdf: "PDF",
  images: "Images",
  office: "Office & files",
};

const CATEGORY_ICONS: Record<string, typeof FileText> = {
  pdf: FileText,
  images: ImageIcon,
  office: Archive,
};

const TOOL_ICONS: Record<string, typeof FileText> = {
  "pdf-merge": Files,
  "pdf-split": Files,
  "pdf-compress": Archive,
  "pdf-compress-target": Archive,
  "pdf-rotate-pages": RotateCw,
  "image-rotate": RotateCw,
  "contact-sheet": Grid3X3,
  "extract-pdf-images": ImageIcon,
  "pdf-to-images": ImageIcon,
  "file-inspector": Search,
  "file-hash": Hash,
  "file-compare": GitCompare,
  "duplicate-finder": GitCompare,
  "eml-viewer": Mail,
  "msg-viewer": Mail,
  "parquet-viewer": Table2,
  "har-analyzer": FileJson,
  "file-type-detector": FileType,
  "office-metadata-remover": ShieldCheck,
  "ocr-pdf": ScanText,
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

function defaultOptions(tool: ConversionHubTool): Record<string, string> {
  const values: Record<string, string> = {};
  for (const option of tool.options || []) {
    values[option.key] = option.default === undefined ? "" : String(option.default);
  }
  return values;
}

export function ConversionHub() {
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("all");
  const [activeTool, setActiveTool] = useState<ConversionHubTool | null>(null);
  const [files, setFiles] = useState<File[]>([]);
  const [options, setOptions] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [outputs, setOutputs] = useState<OutputFile[]>([]);
  const [dragging, setDragging] = useState(false);
  const inputRef = useRef<HTMLInputElement | null>(null);

  const load = useCallback(async () => {
    try {
      setLoadError(null);
      setCatalog(await api.conversionHub());
    } catch (cause) {
      setLoadError(cause instanceof ApiError ? cause.message : "Could not load the conversion tools.");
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

  const openTool = (tool: ConversionHubTool) => {
    setActiveTool(tool);
    setFiles([]);
    setOptions(defaultOptions(tool));
    setOutputs([]);
    setError(null);
    setDragging(false);
  };

  const closeTool = () => {
    if (busy) return;
    setActiveTool(null);
    setFiles([]);
    setOutputs([]);
    setError(null);
  };

  const acceptFiles = (incoming: FileList | File[]) => {
    if (!activeTool) return;
    const next = Array.from(incoming);
    if (next.length === 0) return;
    setFiles((current) => {
      if (activeTool.multiple) return [...current, ...next].slice(0, 40);
      return [next[0]];
    });
    setOutputs([]);
    setError(null);
  };

  const run = async () => {
    if (!activeTool) return;
    if (files.length === 0) {
      setError("Choose at least one file first.");
      return;
    }
    if (!activeTool.multiple && files.length > 1) {
      setError("This tool accepts one file at a time.");
      return;
    }
    setBusy(true);
    setError(null);
    setOutputs([]);
    try {
      const payloadOptions: Record<string, unknown> = {};
      for (const option of activeTool.options || []) {
        const raw = options[option.key];
        if (raw !== undefined && raw !== "") payloadOptions[option.key] = raw;
      }
      const result = await api.runConversionTool(activeTool.id, files, payloadOptions);
      setOutputs(result.outputs);
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "The conversion failed.");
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

  const previewFor = (output: OutputFile): { type: "image" | "text" | "none"; value: string } => {
    try {
      if (output.mime_type.startsWith("image/") && output.size_bytes <= 4 * 1024 * 1024) {
        return { type: "image", value: `data:${output.mime_type};base64,${output.data_base64}` };
      }
      if (
        output.mime_type.startsWith("text/") ||
        output.mime_type === "application/json" ||
        output.mime_type === "application/xml"
      ) {
        const text = new TextDecoder().decode(decodeBase64(output.data_base64).slice(0, 3000));
        return { type: "text", value: text };
      }
    } catch {
      return { type: "none", value: "" };
    }
    return { type: "none", value: "" };
  };

  return (
    <div className="page-shell space-y-6">
      <section className="relative overflow-hidden rounded-3xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-6 md:p-8">
        <div className="pointer-events-none absolute -right-24 -top-24 h-72 w-72 rounded-full bg-[var(--accent)] opacity-[0.07] blur-3xl" />
        <div className="relative max-w-3xl">
          <div className="flex flex-wrap items-center gap-2 text-[11px] font-semibold uppercase tracking-[0.16em] text-secondary">
            <span className="inline-flex items-center gap-1.5 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-raised)] px-3 py-1">
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
              Phase 1 · Core conversions
            </span>
            <span className="inline-flex items-center gap-1.5 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-raised)] px-3 py-1">
              {catalog?.count ?? 54} local tools
            </span>
            <span className="inline-flex items-center gap-1.5 rounded-full border border-[var(--border-subtle)] bg-[var(--bg-raised)] px-3 py-1">
              0 bytes uploaded
            </span>
          </div>
          <h1 className="mt-5 text-4xl font-black leading-[1.05] tracking-tight text-primary md:text-5xl">
            File Conversion{" "}
            <span className="inline-block rounded-xl bg-[#ffd83d] px-2 text-[#111827] shadow-[0_6px_0_#e2b400]">
              hub
            </span>
          </h1>
          <p className="mt-4 max-w-2xl text-sm leading-6 text-secondary">
            Convert PDFs, images, Office documents, archives, email files and data files locally.
            Pick a tool, drop a file, and download the result. No model is called and nothing is stored.
          </p>
          <div className="mt-5 flex flex-wrap items-center gap-2 text-xs text-secondary">
            <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-500/10 px-3 py-1.5 font-semibold text-emerald-600">
              <ShieldCheck size={14} /> Local processing
            </span>
            <span className="inline-flex items-center gap-1.5 rounded-full bg-[var(--accent-subtle)] px-3 py-1.5 font-semibold text-[var(--accent)]">
              <Sparkles size={14} /> Deterministic output
            </span>
            <span className="inline-flex items-center gap-1.5 rounded-full border border-[var(--border-subtle)] px-3 py-1.5">
              PDF · Images · Word · Excel · PowerPoint · ZIP · Email · Data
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
              placeholder="Search conversions, formats or files..."
              aria-label="Search conversion tools"
            />
          </div>
          <div className="flex flex-wrap gap-2">
            {["all", "pdf", "images", "office"].map((id) => {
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
            <p className="font-semibold text-primary">No conversion tool matches your search.</p>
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
            const Icon = TOOL_ICONS[tool.id] ?? CATEGORY_ICONS[tool.category] ?? FileText;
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
                  <span>·</span>
                  {tool.multiple ? "Multiple files" : "One file"}
                </span>
              </button>
            );
          })}
        </div>
      </section>

      {catalog ? (
        <p className="pb-4 text-[11px] text-tertiary">
          {catalog.note} Tools run through the local API and return files directly to this browser.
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
                  {CATEGORY_LABELS[activeTool.category] ?? activeTool.category} · conversion tool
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
              <div
                onDragOver={(event) => {
                  event.preventDefault();
                  setDragging(true);
                }}
                onDragLeave={() => setDragging(false)}
                onDrop={(event) => {
                  event.preventDefault();
                  setDragging(false);
                  acceptFiles(event.dataTransfer.files);
                }}
                className={`flex flex-col items-center justify-center gap-2 rounded-2xl border-2 border-dashed p-7 text-center transition ${
                  dragging
                    ? "border-[var(--accent)] bg-[var(--accent-subtle)]"
                    : "border-[var(--border-subtle)] bg-[var(--bg-canvas)]"
                }`}
              >
                <span className="inline-flex h-11 w-11 items-center justify-center rounded-full bg-[var(--accent)] text-white">
                  <Upload size={20} />
                </span>
                <p className="text-sm font-bold text-primary">
                  Drop {activeTool.multiple ? "files" : "a file"} here, or choose {activeTool.multiple ? "files" : "a file"}
                </p>
                <p className="text-[11px] text-secondary">
                  Accepted: {activeTool.accept === "*/*" ? "any file" : activeTool.accept.replace(/,/g, ", ")}
                </p>
                <input
                  ref={inputRef}
                  type="file"
                  className="hidden"
                  accept={activeTool.accept === "*/*" ? undefined : activeTool.accept}
                  multiple={activeTool.multiple}
                  onChange={(event) => {
                    if (event.target.files) acceptFiles(event.target.files);
                    event.target.value = "";
                  }}
                />
                <button type="button" className="btn-primary mt-1 !py-2 text-xs" onClick={() => inputRef.current?.click()}>
                  Choose {activeTool.multiple ? "files" : "file"}
                </button>
              </div>

              {files.length > 0 ? (
                <div className="space-y-2">
                  <div className="flex items-center justify-between">
                    <p className="text-xs font-semibold text-secondary">
                      Selected {files.length} file{files.length === 1 ? "" : "s"}
                    </p>
                    <button
                      type="button"
                      className="text-[11px] font-semibold text-[var(--accent)] hover:underline"
                      onClick={() => {
                        setFiles([]);
                        setOutputs([]);
                      }}
                    >
                      Clear files
                    </button>
                  </div>
                  <div className="grid gap-2 sm:grid-cols-2">
                    {files.map((file, index) => (
                      <div
                        key={`${file.name}-${index}`}
                        className="flex items-center justify-between gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-raised)] px-3 py-2 text-xs"
                      >
                        <div className="min-w-0">
                          <p className="truncate font-semibold text-primary">{file.name}</p>
                          <p className="text-[10px] text-tertiary">{formatBytes(file.size)}</p>
                        </div>
                        <button
                          type="button"
                          className="rounded-full p-1 text-tertiary hover:text-[var(--danger)]"
                          onClick={() => setFiles((current) => current.filter((_, itemIndex) => itemIndex !== index))}
                          aria-label={`Remove ${file.name}`}
                        >
                          <X size={14} />
                        </button>
                      </div>
                    ))}
                  </div>
                </div>
              ) : null}

              {(activeTool.options || []).length > 0 ? (
                <div className="grid gap-3 sm:grid-cols-2">
                  {activeTool.options.map((option: ConversionHubOption) => (
                    <label key={option.key} className="block text-xs font-semibold text-secondary">
                      {option.label}
                      {option.type === "select" ? (
                        <select
                          className="input mt-1 w-full"
                          value={options[option.key] ?? ""}
                          onChange={(event) =>
                            setOptions((current) => ({ ...current, [option.key]: event.target.value }))
                          }
                        >
                          {(option.choices || []).map((choice) => (
                            <option key={choice} value={choice}>
                              {choice}
                            </option>
                          ))}
                        </select>
                      ) : option.type === "range" ? (
                        <span className="mt-1 flex items-center gap-3">
                          <input
                            type="range"
                            min={option.min ?? 10}
                            max={option.max ?? 100}
                            value={options[option.key] ?? String(option.default ?? 85)}
                            onChange={(event) =>
                              setOptions((current) => ({ ...current, [option.key]: event.target.value }))
                            }
                            className="w-full"
                          />
                          <span className="w-10 text-right text-primary">{options[option.key] ?? option.default}</span>
                        </span>
                      ) : (
                        <input
                          type={option.type === "number" ? "number" : "text"}
                          className="input mt-1 w-full"
                          min={option.min}
                          max={option.max}
                          placeholder={option.placeholder}
                          value={options[option.key] ?? ""}
                          onChange={(event) =>
                            setOptions((current) => ({ ...current, [option.key]: event.target.value }))
                          }
                        />
                      )}
                    </label>
                  ))}
                </div>
              ) : null}

              {error ? (
                <p className="rounded-xl border border-[color-mix(in_srgb,var(--danger)_40%,transparent)] bg-[var(--danger)]/5 p-3 text-xs font-medium text-[var(--danger)]">
                  {error}
                </p>
              ) : null}

              <div className="flex flex-wrap items-center gap-2">
                <button type="button" className="btn-primary inline-flex items-center gap-2 text-sm" onClick={() => void run()} disabled={busy}>
                  {busy ? <Loader2 size={16} className="animate-spin" /> : <Sparkles size={16} />}
                  {busy ? "Converting…" : "Convert now"}
                </button>
                {outputs.length > 0 ? (
                  <button type="button" className="btn-secondary inline-flex items-center gap-2 text-sm" onClick={downloadAll}>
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
                    Conversion complete
                  </div>
                  {outputs.map((output, index) => {
                    const preview = previewFor(output);
                    return (
                      <div key={`${output.filename}-${index}`} className="rounded-2xl border border-[var(--border-subtle)] bg-[var(--bg-raised)] p-4">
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
                            <img src={preview.value} alt={`Preview of ${output.filename}`} className="mx-auto max-h-72 rounded-lg object-contain" />
                          </div>
                        ) : null}
                        {preview.type === "text" ? (
                          <pre className="mt-3 max-h-56 overflow-auto whitespace-pre-wrap break-words rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-canvas)] p-3 text-[11px] leading-5 text-secondary">
                            {preview.value}
                          </pre>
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
