export type WorkflowStatus = 'accepted' | 'running' | 'completed' | 'failed';

export interface AnalyticsRequest {
  requestId: string;
  sessionId?: string;
  text?: string;
  audioReference?: string;
  locale?: string;
  responseModalities?: string[];
}

export interface HealthResponse {
  status: string;
  service: string;
}

export interface RegisteredApplication {
  id: string;
  name: string;
  description?: string;
  [key: string]: unknown;
}

export interface RegisteredCapability {
  id?: string;
  name?: string;
  tool?: string;
  description?: string;
  [key: string]: unknown;
}

export interface DataArtifact {
  id: string;
  schemaVersion: string;
  fields: Array<{ id: string; label?: string; type: string }>;
  rowsReference?: string;
  provenance?: Record<string, unknown>;
}

export type VisualizationMark = string;
export type VisualizationTask = string;
export type VisualizationDataType =
  | 'quantitative' | 'temporal' | 'nominal' | 'ordinal' | 'unknown';

export interface VisualizationEncoding {
  field: string;
  data_type: VisualizationDataType;
  title?: string | null;
}

export interface VisualizationSpec {
  spec_version: '1.0';
  task: VisualizationTask;
  mark: VisualizationMark;
  encodings: Record<string, VisualizationEncoding>;
  aggregation: string | null;
  cardinality: Record<string, number>;
  accessibility_description: string;
  alternatives: Array<{ mark: VisualizationMark; rationale: string }>;
  rationale: string;
}

export interface QueryResult {
  columns: unknown[];
  rows: Array<Record<string, unknown>>;
  metadata: Record<string, unknown>;
  execution_time_ms: number;
}

export interface AnalyticsResult {
  result: QueryResult;
  visualization: VisualizationSpec;
}

export interface DashboardSemanticMetadata {
  title?: string | null;
  description?: string | null;
  units: Record<string, string>;
}

export interface DashboardWidget {
  widget_id: string;
  artifact_id: string;
  title: string;
  position: { row: number; column: number; column_span: number };
  field_ids: string[];
  visualization: VisualizationSpec;
  semantic_metadata: DashboardSemanticMetadata;
}

export interface DashboardSpec {
  spec_version: '1.0';
  title: string;
  purpose: string;
  grid_columns: number;
  widgets: DashboardWidget[];
}
