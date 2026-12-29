import * as stylex from "@stylexjs/stylex";
import {
  borderVars,
  colorVars,
  fontWeightVars,
  localColorVars,
  localRadiusVars,
  spacingVars,
  textSizeVars,
} from "@soiadeck/ui-system-ts/tokens.stylex";

export const browserHostStyles = stylex.create({
  root: {
    flex: "1 1 0",
    minHeight: 0,
    minWidth: 0,
    width: "100%",
    height: "100%",
    display: "flex",
    flexDirection: "column",
    gap: spacingVars["--spacing-3"],
    padding: spacingVars["--spacing-3"],
    overflowY: "auto",
    backgroundColor: colorVars["--color-background-body"],
    color: colorVars["--color-text-primary"],
    boxSizing: "border-box",
  },

  headerCard: {
    padding: spacingVars["--spacing-3"],
    flexShrink: 0,
  },

  headerTitle: {
    fontWeight: fontWeightVars["--font-weight-semibold"],
    fontSize: textSizeVars["--font-size-base"],
    color: colorVars["--color-text-primary"],
  },

  metaText: {
    fontSize: textSizeVars["--font-size-xs"],
    color: colorVars["--color-text-secondary"],
  },

  sessionInputWrap: {
    flex: "1 1 180px",
    minWidth: 140,
    maxWidth: 280,
  },

  bodyGrid: {
    display: "flex",
    flexWrap: "wrap",
    gap: spacingVars["--spacing-3"],
    alignItems: "stretch",
    flex: "1 1 0",
    minHeight: 0,
  },

  tabsColumn: {
    flex: "1 1 260px",
    minWidth: 220,
    maxWidth: 380,
    padding: spacingVars["--spacing-3"],
    display: "flex",
    flexDirection: "column",
    gap: spacingVars["--spacing-2"],
  },

  previewColumn: {
    flex: "2 1 360px",
    minWidth: 280,
    padding: spacingVars["--spacing-3"],
    display: "flex",
    flexDirection: "column",
    gap: spacingVars["--spacing-2"],
  },

  sectionTitle: {
    fontSize: textSizeVars["--font-size-xs"],
    fontWeight: fontWeightVars["--font-weight-semibold"],
    color: colorVars["--color-text-secondary"],
  },

  tabList: {
    display: "flex",
    flexDirection: "column",
    gap: spacingVars["--spacing-2"],
    overflowY: "auto",
    minHeight: 0,
  },

  tabCard: {
    padding: spacingVars["--spacing-2"],
    borderWidth: borderVars["--border-width"],
    borderStyle: "solid",
    borderColor: colorVars["--color-border"],
    borderRadius: localRadiusVars["--radius-box"],
    backgroundColor: colorVars["--color-background-surface"],
    display: "flex",
    flexDirection: "column",
    gap: spacingVars["--spacing-1"],
  },

  tabCardActive: {
    borderColor: colorVars["--color-accent"],
    backgroundColor: colorVars["--color-accent-muted"],
  },

  tabTitle: {
    fontSize: textSizeVars["--font-size-base"],
    fontWeight: fontWeightVars["--font-weight-medium"],
    overflow: "hidden",
    textOverflow: "ellipsis",
    whiteSpace: "nowrap",
    minWidth: 0,
  },

  tabUrl: {
    fontSize: textSizeVars["--font-size-xs"],
    color: colorVars["--color-text-secondary"],
    overflow: "hidden",
    textOverflow: "ellipsis",
    whiteSpace: "nowrap",
    minWidth: 0,
  },

  previewSurface: {
    flex: "1 1 260px",
    minHeight: 220,
    display: "flex",
    alignItems: "center",
    justifyContent: "center",
    overflow: "hidden",
    borderWidth: borderVars["--border-width"],
    borderStyle: "solid",
    borderColor: localColorVars["--line-2"],
    borderRadius: localRadiusVars["--radius-box"],
    backgroundColor: colorVars["--color-background-surface"],
  },

  previewImage: {
    width: "100%",
    height: "100%",
    maxHeight: 460,
    objectFit: "contain",
    display: "block",
  },

  noteInputWrap: {
    flex: "1 1 200px",
    minWidth: 160,
  },

  noticeBanner: {
    paddingBlock: spacingVars["--spacing-1-5"],
    paddingInline: spacingVars["--spacing-2"],
    borderRadius: localRadiusVars["--radius-pill-sm"],
    borderWidth: borderVars["--border-width"],
    borderStyle: "solid",
    borderColor: colorVars["--color-border"],
    backgroundColor: colorVars["--color-background-surface"],
    fontSize: textSizeVars["--font-size-xs"],
    color: colorVars["--color-text-primary"],
  },

  noticeBannerWarn: {
    borderColor: colorVars["--color-warning"],
    backgroundColor: colorVars["--color-warning-muted"],
    color: colorVars["--color-text-warning"],
  },

  controlFooter: {
    flexShrink: 0,
    padding: spacingVars["--spacing-3"],
  },
});
