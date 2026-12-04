# ADR 0005 — A desktop app that drives the user's own Bambu Studio

- Status: accepted
- Date: 2026-12-04

## Context
The goal is that anyone can use anyplanar without a command line. A Bambu Studio plugin would be the
most seamless, but Bambu Studio has no plugin API. It offers three ways in:
- its command line (`--slice`, `--load-settings`, `--export-3mf`);
- opening `.gcode.3mf` files, which go straight to its preview and the Print / Send dialog;
- per-process post-processing scripts (`post_process`, run after every slice with the G-code path appended;
  a non-zero exit shows the script's stderr and blocks the print).

Options considered:
1. **Fork Bambu Studio** with anyplanar built in. This is the deepest integration, but it means a large
   C++ fork to rebase on every release, and users would have to replace their slicer.
2. **Post-processing script only.** Users would paste a command into Bambu Studio's settings and slice a
   pre-squashed model by hand. It works, but it's fiddly and fails silently if anything is moved or rotated.
3. **Desktop app that drives the user's own Bambu Studio.** One button: anyplanar slices in the background
   through the CLI, finishes the G-code, and hands back a `.gcode.3mf` that opens in Bambu Studio for
   printing. Option 2 stays available as an advanced path: an editable project with the hook already set.

## Decision
Option 3. The app is a small local web server plus a page (three.js viewer), shown in a native window
through pywebview (WebView2 on Windows, WKWebView on macOS) or in the browser as a fallback. It's packaged
with PyInstaller and built for Windows, macOS and Linux in GitHub Actions. The same executable is the
post-processing hook (`--postprocess`). The app, the CLI and the hook all share one engine (`engine.py`).

## Consequences
- + The user keeps their slicer, profiles, printer connection and print flow. anyplanar never sends jobs
  to the printer itself.
- + Nothing to configure for the common case: Bambu Studio is found automatically, and the stock P1S 0.4 /
  PLA Basic profiles ship with the app.
- + A final collision check runs on every file, however it was sliced (app, manual, or hook).
- − The CLI flags and the project/hook format come from Bambu Studio's source and still need checking
  against a real install; they may change between Bambu Studio versions. Manual mode is the fallback.
- − Re-slicing the finished file in Bambu Studio throws away the curved layers. The app says so on the
  results screen, and the editable-project path exists for people who want to change settings.
- − The app is unsigned for now, so macOS Gatekeeper and Windows SmartScreen warn on first launch.
