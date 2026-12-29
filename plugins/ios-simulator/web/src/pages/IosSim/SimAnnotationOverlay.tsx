import { useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import { Button, TextInput } from "@soiadeck/ui-system-ts";
import * as stylex from "@stylexjs/stylex";
import { iosSimStyles as styles } from "./iossim.stylex";
import type { AnnotationShape, FramePayload, NormalizedPoint } from "./types";

const CANVAS_BG_FALLBACK = "rgb(28, 28, 30)";
const CANVAS_MARK_COLOR = "rgb(229, 72, 77)";
const CANVAS_MARK_TEXT = "rgb(255, 255, 255)";

function clamp01(value: number): number {
  return Math.max(0, Math.min(1, value));
}

function normalizedFromEvent(event: ReactPointerEvent<HTMLDivElement>): NormalizedPoint {
  const rect = event.currentTarget.getBoundingClientRect();
  if (rect.width <= 0 || rect.height <= 0) return { x: 0, y: 0 };
  return {
    x: clamp01((event.clientX - rect.left) / rect.width),
    y: clamp01((event.clientY - rect.top) / rect.height),
  };
}

function buildEllipse(start: NormalizedPoint, end: NormalizedPoint, id: string): AnnotationShape {
  return {
    id,
    kind: "ellipse",
    cx: (start.x + end.x) / 2,
    cy: (start.y + end.y) / 2,
    rx: Math.abs(end.x - start.x) / 2,
    ry: Math.abs(end.y - start.y) / 2,
  };
}

export interface SimAnnotationOverlayProps {
  readonly annotations: readonly AnnotationShape[];
  readonly note: string;
  readonly onAddAnnotation: (shape: AnnotationShape) => void;
}

export function SimAnnotationOverlay({
  annotations,
  note,
  onAddAnnotation,
}: SimAnnotationOverlayProps) {
  const startRef = useRef<NormalizedPoint | null>(null);
  const [draft, setDraft] = useState<AnnotationShape | null>(null);

  const handlePointerDown = (event: ReactPointerEvent<HTMLDivElement>) => {
    event.stopPropagation();
    const point = normalizedFromEvent(event);
    startRef.current = point;
    event.currentTarget.setPointerCapture(event.pointerId);
    setDraft(buildEllipse(point, point, "draft"));
  };

  const handlePointerMove = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (!startRef.current) return;
    event.stopPropagation();
    setDraft(buildEllipse(startRef.current, normalizedFromEvent(event), "draft"));
  };

  const finishStroke = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (!startRef.current) return;
    event.stopPropagation();
    const end = normalizedFromEvent(event);
    const shape = buildEllipse(
      startRef.current,
      end,
      `mark-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
    );
    startRef.current = null;
    setDraft(null);
    if ((shape.rx ?? 0) >= 0.015 || (shape.ry ?? 0) >= 0.015) {
      onAddAnnotation(shape);
    }
  };

  const allShapes = draft ? [...annotations, draft] : annotations;
  const lastShape = annotations.length > 0 ? annotations[annotations.length - 1] : null;
  const trimmedNote = note.trim();

  return (
    <div
      {...stylex.props(styles.annotationLayer)}
      onPointerDown={handlePointerDown}
      onPointerMove={handlePointerMove}
      onPointerUp={finishStroke}
      onPointerCancel={finishStroke}
      data-testid="ios-annotation-layer"
    >
      <svg
        {...stylex.props(styles.annotationSvg)}
        viewBox="0 0 100 100"
        preserveAspectRatio="none"
        aria-hidden="true"
      >
        {allShapes.map((shape) =>
          shape.kind === "ellipse" ? (
            <ellipse
              key={shape.id}
              cx={(shape.cx ?? 0) * 100}
              cy={(shape.cy ?? 0) * 100}
              rx={(shape.rx ?? 0) * 100}
              ry={(shape.ry ?? 0) * 100}
              vectorEffect="non-scaling-stroke"
            />
          ) : shape.points && shape.points.length > 1 ? (
            <polyline
              key={shape.id}
              points={shape.points.map((pt) => `${pt.x * 100},${pt.y * 100}`).join(" ")}
              vectorEffect="non-scaling-stroke"
            />
          ) : null,
        )}
      </svg>
      {lastShape && trimmedNote.length > 0 ? (
        <span
          {...stylex.props(
            styles.annotationNoteBadge,
            styles.annotationNoteBadgeAt(
              `${Math.min(72, Math.max(4, ((lastShape.cx ?? 0.5) - 0.1) * 100))}%`,
              `${Math.min(88, Math.max(4, ((lastShape.cy ?? 0.5) + (lastShape.ry ?? 0.08) + 0.02) * 100))}%`,
            ),
          )}
        >
          {trimmedNote}
        </span>
      ) : null}
    </div>
  );
}

export interface SimAnnotationSendBarLabels {
  readonly countText: string;
  readonly hintText: string;
  readonly noteLabel: string;
  readonly notePlaceholder: string;
  readonly undo: string;
  readonly clear: string;
  readonly cancel: string;
  readonly send: string;
}

export interface SimAnnotationSendBarProps {
  readonly count: number;
  readonly note: string;
  readonly sending: boolean;
  readonly labels: SimAnnotationSendBarLabels;
  readonly onNoteChange: (note: string) => void;
  readonly onUndo: () => void;
  readonly onClear: () => void;
  readonly onCancel: () => void;
  readonly onSend: () => void;
}

export function SimAnnotationSendBar({
  count,
  note,
  sending,
  labels,
  onNoteChange,
  onUndo,
  onClear,
  onCancel,
  onSend,
}: SimAnnotationSendBarProps) {
  return (
    <div {...stylex.props(styles.sendBar)} data-testid="ios-annotation-sendbar">
      <div {...stylex.props(styles.sendBarRow)}>
        <div {...stylex.props(styles.grow)}>
          <TextInput
            type="text"
            xstyle={styles.noteInput}
            value={note}
            aria-label={labels.noteLabel}
            placeholder={labels.notePlaceholder}
            onChange={(event) => onNoteChange(event.target.value)}
          />
        </div>
        {count > 0 ? (
          <>
            <Button size="xs" variant="ghost" label={labels.undo} onClick={onUndo} disabled={sending} />
            <Button size="xs" variant="ghost" label={labels.clear} onClick={onClear} disabled={sending} />
          </>
        ) : null}
      </div>
      <div {...stylex.props(styles.sendBarRow)}>
        <span {...stylex.props(styles.grow)}>{count > 0 ? labels.countText : labels.hintText}</span>
        <Button size="sm" variant="ghost" label={labels.cancel} onClick={onCancel} disabled={sending} />
        <Button
          size="sm"
          variant="primary"
          label={labels.send}
          onClick={onSend}
          disabled={sending}
          isLoading={sending}
        />
      </div>
    </div>
  );
}

function loadImage(src: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error("frame_decode_failed"));
    img.src = src;
  });
}

export interface RenderedAnnotationResult {
  readonly dataUrl: string;
  readonly mimeType: string;
  readonly width: number;
  readonly height: number;
}

/** Composite the latest simulator frame with vector annotations into a single PNG. */
export async function renderAnnotatedImage(
  frame: FramePayload | null,
  annotations: readonly AnnotationShape[],
  note: string,
  fallbackWidth: number,
  fallbackHeight: number,
): Promise<RenderedAnnotationResult | null> {
  if (typeof document === "undefined") return null;
  const width = frame?.width && frame.width > 0 ? frame.width : Math.max(1, fallbackWidth);
  const height = frame?.height && frame.height > 0 ? frame.height : Math.max(1, fallbackHeight);
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;

  if (frame?.data_b64) {
    try {
      const image = await loadImage(`data:${frame.mime_type || "image/png"};base64,${frame.data_b64}`);
      ctx.drawImage(image, 0, 0, width, height);
    } catch {
      ctx.fillStyle = CANVAS_BG_FALLBACK;
      ctx.fillRect(0, 0, width, height);
    }
  } else {
    ctx.fillStyle = CANVAS_BG_FALLBACK;
    ctx.fillRect(0, 0, width, height);
  }

  const strokeWidth = Math.max(3, Math.round(Math.min(width, height) * 0.008));
  ctx.strokeStyle = CANVAS_MARK_COLOR;
  ctx.fillStyle = CANVAS_MARK_COLOR;
  ctx.lineWidth = strokeWidth;
  ctx.lineCap = "round";
  ctx.lineJoin = "round";

  for (const shape of annotations) {
    if (shape.kind === "ellipse") {
      ctx.beginPath();
      ctx.ellipse(
        (shape.cx ?? 0) * width,
        (shape.cy ?? 0) * height,
        Math.max(1, (shape.rx ?? 0) * width),
        Math.max(1, (shape.ry ?? 0) * height),
        0,
        0,
        Math.PI * 2,
      );
      ctx.stroke();
    } else if (shape.points && shape.points.length > 1) {
      ctx.beginPath();
      ctx.moveTo(shape.points[0]!.x * width, shape.points[0]!.y * height);
      for (let idx = 1; idx < shape.points.length; idx += 1) {
        ctx.lineTo(shape.points[idx]!.x * width, shape.points[idx]!.y * height);
      }
      ctx.stroke();
    }
  }

  const trimmed = note.trim();
  if (trimmed.length > 0 && annotations.length > 0) {
    const anchor = annotations[annotations.length - 1]!;
    const fontSize = Math.max(14, Math.round(width * 0.036));
    ctx.font = `600 ${fontSize}px -apple-system, BlinkMacSystemFont, sans-serif`;
    const padX = Math.round(fontSize * 0.6);
    const padY = Math.round(fontSize * 0.35);
    const textWidth = Math.min(width - padX * 2 - 16, ctx.measureText(trimmed).width);
    const boxW = textWidth + padX * 2;
    const boxH = fontSize + padY * 2;
    const rawX = (anchor.cx ?? 0.5) * width - boxW / 2;
    const rawY = ((anchor.cy ?? 0.5) + (anchor.ry ?? 0.06)) * height + 8;
    const boxX = Math.max(8, Math.min(width - boxW - 8, rawX));
    const boxY = Math.max(8, Math.min(height - boxH - 8, rawY));
    ctx.fillStyle = CANVAS_MARK_COLOR;
    ctx.fillRect(boxX, boxY, boxW, boxH);
    ctx.fillStyle = CANVAS_MARK_TEXT;
    ctx.textBaseline = "middle";
    ctx.fillText(trimmed, boxX + padX, boxY + boxH / 2, textWidth);
  }

  return {
    dataUrl: canvas.toDataURL("image/png"),
    mimeType: "image/png",
    width,
    height,
  };
}
