---
name: AGENT-GUARD
description: A restrained, dark demonstration workspace.
colors:
  accent: "#e03a41"
  canvas: "#050506"
  surface: "#141416"
  text: "#ebebec"
  muted: "#a4a4aa"
  border: "#303035"
typography:
  body:
    fontFamily: "Cantarell, ui-sans-serif, system-ui, sans-serif"
  technical:
    fontFamily: "ui-monospace, SFMono-Regular, Consolas, monospace"
---

# Design System: AGENT-GUARD

## Direction

A quiet, dark workspace built around the conversation. Near-black surfaces and restrained gray typography keep the interface legible; red appears in focus states, selected details, and the ambient background. The sign-in screen uses a centered outlined ASCII wordmark and an orbital security shield beside the form. The signed-in workspace uses the same wordmark in its history sidebar.

## Chat layout

The chat fills the available viewport. A compact header holds the current conversation title and controls for the history sidebar and prompt monitor. The sidebar starts closed. When opened, it shows locally saved conversations, an actions menu for renaming or deleting each conversation, a new-chat button, and a right-aligned logout control. The optional prompt monitor shows a clearly labeled simulated flow, not real validation or tool activity. On narrow screens the panels overlay the chat and can be dismissed with their scrims.

The conversation scrolls independently above a bounded composer. An empty conversation centers the greeting and supporting text. User messages align right in translucent black bubbles that fit their contents up to a responsive maximum width. Assistant replies are left aligned without a bubble. Preserve whitespace and wrap long strings in both.

## Background and composer

The chat background is a dark watercolor-inspired field: charcoal and black with a drifting, muted red pigment pool. It is decorative and must stay subdued enough for the conversation to remain readable. The WebGL animation pauses when the page is hidden or the canvas is offscreen, and renders a still frame for reduced motion. A near-black surface is the fallback when WebGL is unavailable.

The single-line composer sits above a brief privacy note. Its translucent dark surface uses the liquid-glass treatment with softened edges and backdrop blur. The text field, connection label, character count, and send or stop control remain usable above the decorative glass. Focus has a visible warm border; status and storage messages appear above the composer. Keep the disclosure that replies are simulated and history is stored on this browser.

## Typography and interaction

Use locally hosted Cantarell for reading and controls, and monospace for the wordmark and small technical labels. Do not load remote fonts. Preserve clear focus indicators, readable contrast, visible error and status feedback, invitation-only access, and the demonstration labels. Panel transitions and press feedback are restrained and respect reduced-motion preferences. The Dot Matrix response-loading indicator accompanies accessible status text and is static for reduced motion.
