import { describe, expect, it } from 'vitest';
import type { AnalyticsRequest, DataArtifact, VisualizationSpec } from './contracts';

describe('shared frontend contracts', () => {
  it('allows request metadata without source-specific fields', () => {
    const request: AnalyticsRequest = { requestId: 'request-1', text: 'Summarize the available data' };
    expect(request.requestId).toBe('request-1');
  });

  it('models data fields dynamically', () => {
    const artifact: DataArtifact = {
      id: 'artifact-1', schemaVersion: '1', fields: [{ id: 'field-1', type: 'number' }],
    };
    expect(artifact.fields[0].id).toBe('field-1');
  });

  it('accepts a renderer-neutral spec that references returned result fields', () => {
    const spec: VisualizationSpec = {
      spec_version: '1.0',
      task: 'trend',
      mark: 'line',
      encodings: {
        x: { field: 'dimension_1', data_type: 'temporal', title: 'Observation time' },
        y: { field: 'measure_result', data_type: 'quantitative', title: 'Signal' },
      },
      aggregation: 'avg',
      cardinality: { dimension_1: 3, measure_result: 3 },
      accessibility_description: 'Line view of Signal by Observation time.',
      alternatives: [{ mark: 'table', rationale: 'Accessible data view.' }],
      rationale: 'A temporal dimension and numeric measure support a trend.',
    };

    expect(spec.encodings.x.field).toBe('dimension_1');
    expect(spec.mark).toBe('line');
  });
});
