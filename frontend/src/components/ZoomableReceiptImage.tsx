"use client";

import React, { useRef, useState } from "react";

interface ZoomableReceiptImageProps {
  src: string;
  alt: string;
  defaultMagnifier?: boolean;
}

export default function ZoomableReceiptImage({
  src,
  alt,
  defaultMagnifier = true,
}: ZoomableReceiptImageProps) {
  const [magnifierOn, setMagnifierOn] = useState(defaultMagnifier);
  const [lensZoom, setLensZoom] = useState<number>(2.5);
  const [scale, setScale] = useState<number>(1);
  const [hovering, setHovering] = useState(false);
  const [lensPos, setLensPos] = useState({ x: 0, y: 0, pctX: 50, pctY: 50, w: 0, h: 0 });
  const imgRef = useRef<HTMLImageElement | null>(null);

  const LENS_SIZE = 210;

  function handleMouseMove(e: React.MouseEvent<HTMLDivElement>) {
    if (!magnifierOn || !imgRef.current) return;
    const rect = imgRef.current.getBoundingClientRect();
    const x = e.clientX - rect.left;
    const y = e.clientY - rect.top;
    if (x < 0 || y < 0 || x > rect.width || y > rect.height) {
      setHovering(false);
      return;
    }
    setLensPos({
      x,
      y,
      pctX: (x / rect.width) * 100,
      pctY: (y / rect.height) * 100,
      w: rect.width,
      h: rect.height,
    });
    setHovering(true);
  }

  function zoomIn() {
    setScale((s) => Math.min(3.5, Math.round((s + 0.25) * 100) / 100));
  }

  function zoomOut() {
    setScale((s) => Math.max(1, Math.round((s - 0.25) * 100) / 100));
  }

  function resetZoom() {
    setScale(1);
  }

  return (
    <div className="space-y-2">
      {/* Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 bg-slate-50 px-3 py-1.5 text-xs">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setMagnifierOn((v) => !v)}
            className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 font-semibold transition ${
              magnifierOn
                ? "bg-amber-600 text-white shadow-sm hover:bg-amber-700"
                : "border border-slate-300 bg-white text-slate-700 hover:bg-slate-100"
            }`}
          >
            <svg
              className="h-3.5 w-3.5"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.2"
              strokeLinecap="round"
              strokeLinejoin="round"
            >
              <circle cx="11" cy="11" r="7" />
              <line x1="21" y1="21" x2="16.65" y2="16.65" />
              <line x1="11" y1="8" x2="11" y2="14" />
              <line x1="8" y1="11" x2="14" y2="11" />
            </svg>
            Magnifier: {magnifierOn ? "ON" : "OFF"}
          </button>

          {magnifierOn && (
            <select
              value={lensZoom}
              onChange={(e) => setLensZoom(Number(e.target.value))}
              aria-label="Magnifier strength"
              className="rounded border border-slate-300 bg-white px-2 py-1 text-xs font-medium text-slate-700 focus:border-amber-500 focus:outline-none"
            >
              <option value={2}>2x Lens</option>
              <option value={2.5}>2.5x Lens</option>
              <option value={3}>3x Lens</option>
              <option value={4}>4x Lens</option>
            </select>
          )}
        </div>

        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={zoomOut}
            disabled={scale <= 1}
            className="rounded border border-slate-300 bg-white px-2 py-1 font-bold text-slate-700 hover:bg-slate-100 disabled:opacity-40"
            title="Zoom Out"
          >
            −
          </button>
          <span className="min-w-[46px] text-center font-mono font-semibold text-slate-700">
            {Math.round(scale * 100)}%
          </span>
          <button
            type="button"
            onClick={zoomIn}
            disabled={scale >= 3.5}
            className="rounded border border-slate-300 bg-white px-2 py-1 font-bold text-slate-700 hover:bg-slate-100 disabled:opacity-40"
            title="Zoom In"
          >
            +
          </button>
          {scale > 1 && (
            <button
              type="button"
              onClick={resetZoom}
              className="rounded border border-slate-300 bg-white px-2 py-1 font-medium text-slate-600 hover:bg-slate-100"
            >
              Reset
            </button>
          )}
        </div>
      </div>

      {/* Scrollable Image Container */}
      <div className="max-h-[70vh] overflow-auto rounded-lg border border-slate-200 bg-slate-50 shadow-sm">
        <div
          className={`relative inline-block w-full select-none ${
            magnifierOn ? "cursor-zoom-in" : "cursor-default"
          }`}
          style={{
            width: `${scale * 100}%`,
          }}
          onMouseMove={handleMouseMove}
          onMouseLeave={() => setHovering(false)}
        >
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            ref={imgRef}
            src={src}
            alt={alt}
            draggable={false}
            className="block w-full object-contain"
          />

          {/* Floating Magnifying Glass Lens */}
          {magnifierOn && hovering && lensPos.w > 0 && (
            <div
              className="pointer-events-none absolute z-20 rounded-full border-2 border-amber-500 shadow-2xl ring-2 ring-white/80"
              style={{
                width: `${LENS_SIZE}px`,
                height: `${LENS_SIZE}px`,
                left: `${Math.max(
                  0,
                  Math.min(lensPos.w - LENS_SIZE, lensPos.x - LENS_SIZE / 2)
                )}px`,
                top: `${Math.max(
                  0,
                  Math.min(lensPos.h - LENS_SIZE, lensPos.y - LENS_SIZE / 2)
                )}px`,
                backgroundImage: `url("${src}")`,
                backgroundRepeat: "no-repeat",
                backgroundSize: `${lensPos.w * lensZoom}px ${
                  lensPos.h * lensZoom
                }px`,
                backgroundPosition: `${
                  -(lensPos.x * lensZoom - LENS_SIZE / 2)
                }px ${-(lensPos.y * lensZoom - LENS_SIZE / 2)}px`,
                backgroundColor: "#fff",
              }}
            />
          )}
        </div>
      </div>

      {magnifierOn && (
        <p className="text-[11px] text-slate-500">
          Hover over any part of the receipt to magnify handwritten text.
        </p>
      )}
    </div>
  );
}
