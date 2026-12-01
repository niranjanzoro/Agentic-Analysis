import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import type { AnalyticsResult, DashboardSpec } from './contracts';
import { DashboardView } from './DashboardView';

describe('generic dashboard renderer', () => {
  it('renders declarative widgets from artifact references', () => {
    const analysis: AnalyticsResult = {
      result: {
        columns: [{ id: 'dimension_1' }, { id: 'measure_result' }],
        rows: [
          { dimension_1: '2026-01-01', measure_result: 2 },
          { dimension_1: '2026-01-02', measure_result: 4 },
        ],
        metadata: {},
        execution_time_ms: 2,
      },
      visualization: {
        spec_version: '1.0',
        task: 'trend',
        mark: 'line',
        encodings: {
          x: { field: 'dimension_1', data_type: 'temporal', title: 'Sample time' },
          y: { field: 'measure_result', data_type: 'quantitative', title: 'Intensity' },
        },
        aggregation: 'avg',
        cardinality: { dimension_1: 2, measure_result: 2 },
        accessibility_description: 'Line view of Intensity by Sample time.',
        alternatives: [],
        rationale: 'Runtime temporal field and measure.',
      },
    };
    const dashboard: DashboardSpec = {
      spec_version: '1.0',
      title: 'Inspect sample measurements',
      purpose: 'Inspect sample measurements',
      grid_columns: 12,
      widgets: [{
        widget_id: 'widget-1',
        artifact_id: 'artifact-1',
        title: 'Intensity through time',
        position: { row: 0, column: 0, column_span: 6 },
        field_ids: ['dimension_1', 'measure_result'],
        visualization: analysis.visualization,
        semantic_metadata: {
          description: 'A runtime-generated view.',
          units: { measure_result: 'relative units' },
        },
      }],
    };

    const html = renderToStaticMarkup(createElement(DashboardView, {
      dashboard,
      results: { 'artifact-1': analysis },
    }));

    expect(html).toContain('Inspect sample measurements');
    expect(html).toContain('Intensity through time');
    expect(html).toContain('relative units');
    expect(html).toContain('<polyline');
  });
});
