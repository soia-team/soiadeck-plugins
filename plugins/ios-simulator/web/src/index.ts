export { IosSimPane } from "./pages/IosSim/IosSimPane";
export type { IosSimPaneProps } from "./pages/IosSim/IosSimPane";
export { PluginIosSimulatorPanel, WorkspacePanel } from "./contributions";
export type { WorkspacePanelProps } from "./contributions";
export {
  createMessagePortPanelBridgeSender,
  createPanelComposerAttachMessage,
  deliverComposerAttachment,
  setPanelBridgeSender,
} from "./pages/IosSim/use-ios-sim";
export type {
  ComposerAttachCallback,
  PanelBridgeDeliveryResult,
  PanelBridgeHostReply,
  PanelBridgeMessage,
  PanelBridgeSender,
  PanelBridgeSenderResult,
} from "./pages/IosSim/use-ios-sim";
export { SimPhoneOutlineIcon } from "./pages/IosSim/SimIcons";
export type { ComposerAttachmentPayload } from "./pages/IosSim/types";
