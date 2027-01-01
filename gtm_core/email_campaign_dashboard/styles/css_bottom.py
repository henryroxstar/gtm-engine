"""Static dashboard stylesheet CSS — bottom half of the pre-split styles.py literal.

Split from email_campaign_dashboard/styles.py (PRD-101 PI-R4.1 Batch 6.10a): the 721-line
CSS literal is data; it is carried in two <=500-LOC halves whose concatenation is
byte-identical to the pre-split ``_STATIC_STYLESHEET_BODY`` (proved at split time).
"""

from __future__ import annotations

__all__ = ["_CSS_BODY_BOTTOM"]

_CSS_BODY_BOTTOM = """  color: var(--muted);
  pointer-events: none;
  font-size: 14px;
}
.roster-search-input {
  width: 100%;
  padding: 9px 36px 9px 38px;
  background: var(--wash);
  border: 1px solid var(--line);
  border-radius: 10px;
  color: var(--ink);
  font-family: inherit;
  font-size: 13.5px;
  outline: none;
  transition: border-color .2s;
}
.roster-search-input:focus {
  border-color: var(--accent);
}
.roster-search-input::placeholder {
  color: var(--muted);
  opacity: 0.8;
}
.roster-search-clear {
  position: absolute;
  right: 12px;
  top: 50%;
  transform: translateY(-50%);
  background: none;
  border: none;
  color: var(--muted);
  font-size: 16px;
  cursor: pointer;
  padding: 2px 6px;
  border-radius: 4px;
}
.roster-search-clear:hover {
  color: var(--ink);
}
.roster-pills {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.roster-pill {
  padding: 6px 14px;
  border-radius: 999px;
  background: var(--wash);
  border: 1px solid var(--line);
  color: var(--muted);
  font-size: 12.5px;
  font-weight: 500;
  cursor: pointer;
  transition: all .2s ease;
  user-select: none;
}
.roster-pill:hover {
  background: var(--pill-bg);
  color: var(--ink);
}
.roster-pill.active {
  background: var(--accent);
  color: var(--bg);
  border-color: var(--accent);
  font-weight: 600;
}
th.sortable {
  cursor: pointer;
  user-select: none;
  transition: color .15s ease;
}
th.sortable:hover {
  color: var(--ink);
}
.sort-indicator {
  display: inline-block;
  margin-left: 4px;
  font-size: 10px;
  color: var(--teal);
}
.sort-indicator.dim {
  color: var(--muted);
  opacity: 0.4;
}
.roster-empty-notice {
  text-align: center;
  padding: 32px 16px;
  color: var(--muted);
  font-size: 14px;
}

/* Email Variants Toolbar & Controls */
.email-toolbar {
  display: flex;
  flex-direction: column;
  gap: 12px;
  margin: 16px 0 18px;
}
.email-search-bar {
  position: relative;
  max-width: 480px;
}
.email-search-icon {
  position: absolute;
  left: 14px;
  top: 50%;
  transform: translateY(-50%);
  color: var(--muted);
  pointer-events: none;
  font-size: 14px;
}
.email-search-input {
  width: 100%;
  padding: 9px 36px 9px 38px;
  background: var(--wash);
  border: 1px solid var(--line);
  border-radius: 10px;
  color: var(--ink);
  font-family: inherit;
  font-size: 13.5px;
  outline: none;
  transition: border-color .2s;
}
.email-search-input:focus {
  border-color: var(--accent);
}
.email-search-input::placeholder {
  color: var(--muted);
  opacity: 0.8;
}
.email-search-clear {
  position: absolute;
  right: 12px;
  top: 50%;
  transform: translateY(-50%);
  background: none;
  border: none;
  color: var(--muted);
  font-size: 16px;
  cursor: pointer;
  padding: 2px 6px;
  border-radius: 4px;
}
.email-search-clear:hover {
  color: var(--ink);
}
.email-pills {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.email-pill {
  padding: 6px 14px;
  border-radius: 999px;
  background: var(--wash);
  border: 1px solid var(--line);
  color: var(--muted);
  font-size: 12.5px;
  font-weight: 500;
  cursor: pointer;
  transition: all .2s ease;
  user-select: none;
}
.email-pill:hover {
  background: var(--pill-bg);
  color: var(--ink);
}
.email-pill.active {
  background: var(--accent);
  color: var(--bg);
  border-color: var(--accent);
  font-weight: 600;
}

/* Campaign Card Visual Hierarchy */
.campaign-card {
  background: var(--wash);
  border: 1px solid var(--line);
  border-radius: 14px;
  padding: 18px 22px;
  margin-bottom: 16px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  transition: border-color .2s ease;
}
.campaign-card:hover {
  border-color: var(--accent);
}
.campaign-card-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.campaign-card-title {
  font-size: 16px;
  font-weight: 600;
  color: var(--ink);
  display: flex;
  align-items: center;
  gap: 10px;
}
.campaign-card-metrics {
  font-size: 13px;
  color: var(--muted);
  display: flex;
  align-items: center;
  gap: 12px;
}
.campaign-card-metrics strong {
  color: var(--ink);
}

/* Visual Lede Status Progress & Bottleneck Cards */
.lede-progress-card {
  background: var(--wash);
  border: 1px solid var(--line);
  border-radius: 12px;
  padding: 16px 20px;
  margin: 16px 0 20px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.lede-progress-title {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 13px;
  font-weight: 600;
  color: var(--ink);
}
.lede-progress-bar {
  display: flex;
  height: 12px;
  border-radius: 9999px;
  overflow: hidden;
  background: var(--pill-bg);
  gap: 2px;
}
.lede-progress-seg {
  height: 100%;
  transition: width .3s ease;
}
.lede-progress-seg.seg-live {
  background: var(--ok);
}
.lede-progress-seg.seg-yours {
  background: var(--accent);
}
.lede-progress-seg.seg-held {
  /* Neutral, not warn: "being reworked" is a queue state, not a number the operator
     should distrust — a warn colour with no data-warn reason is exactly what
     tests/contracts/test_dashboard_colour_reasons.py refuses to let through. */
  background: var(--muted);
}
.lede-progress-seg.seg-staging {
  background: var(--teal);
}
.lede-progress-legend {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  font-size: 12px;
  color: var(--muted);
}
.lede-progress-item {
  display: flex;
  align-items: center;
  gap: 6px;
}
.lede-progress-dot {
  width: 8px;
  height: 8px;
  border-radius: 999px;
  display: inline-block;
}

/* Lens Toolbar & Strategic Intelligence Pills */
.lens-toolbar {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 24px;
  padding: 12px 18px;
  background: var(--wash);
  border: 1px solid var(--line);
  border-radius: 14px;
}
.lens-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--muted);
  text-transform: uppercase;
  letter-spacing: 0.06em;
}
.lens-pills {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.lens-pill {
  padding: 6px 14px;
  border-radius: 9999px;
  background: var(--panel-glass);
  border: 1px solid var(--line);
  color: var(--muted);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  transition: all .2s cubic-bezier(0.16, 1, 0.3, 1);
  user-select: none;
}
.lens-pill:hover {
  background: var(--pill-bg);
  color: var(--ink);
}
.lens-pill.active {
  background: var(--accent);
  color: var(--bg);
  border-color: var(--accent);
  font-weight: 600;
  box-shadow: 0 2px 10px var(--glow-blue);
}
.insight-card-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 12px;
  flex-wrap: wrap;
}
.insight-card-header h2 {
  margin: 4px 0 0 0;
  font-size: 17px;
  color: var(--ink);
}
.insight-card-meta {
  display: flex;
  align-items: center;
  gap: 8px;
}
.insight-card-body {
  font-size: 13.5px;
  color: var(--ink);
  line-height: 1.6;
  opacity: 0.95;
}
.insight-card-body p {
  margin: 6px 0;
}
.insight-card-body strong {
  color: var(--teal);
}
"""
