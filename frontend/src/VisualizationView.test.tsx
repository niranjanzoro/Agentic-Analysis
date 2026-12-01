import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import type { AnalyticsResult } from './contracts';
import { AnalyticsResultView, registerVisualizationRenderer } from './VisualizationView';

describe('generic visualization renderer', () => {
  it('renders the selected encoding fields without schema-specific knowledge', () => {
    const value: AnalyticsResult = {
      result: {
        columns: [{ id: 'dimension_1' }, { id: 'measure_result' }],
        rows: [
          { dimension_1: '2026-02-02', measure_result: 4 },
          { dimension_1: '2026-02-01', measure_result: 2 },
        ],
        metadata: {},
        execution_time_ms: 3,
      },
      visualization: {
        spec_version: '1.0',
        task: 'trend',
        mark: 'line',
        encodings: {
          x: { field: 'dimension_1', data_type: 'temporal', title: 'Sample time' },
          y: { field: 'measure_result', data_type: 'quantitative', title: 'Amplitude' },
        },
        aggregation: 'avg',
        cardinality: { dimension_1: 2, measure_result: 2 },
        accessibility_description: 'Line view of Amplitude by Sample time; 2 result rows.',
        alternatives: [{ mark: 'table', rationale: 'Accessible alternative.' }],
        rationale: 'Runtime time and measure fields support a trend.',
      },
    };

    const html = renderToStaticMarkup(createElement(AnalyticsResultView, { value }));

    expect(html).toContain('<svg');
    expect(html).toContain('<polyline');
    expect(html).toContain('Sample time');
    expect(html).toContain('Amplitude');
    expect(html).toContain('2026-02-01');
  });

  it('falls back to a generic table for a table specification', () => {
    const value: AnalyticsResult = {
      result: {
        columns: [{ id: 'reading_code' }, { id: 'reading_value' }],
        rows: [{ reading_code: 'r-1', reading_value: 12 }],
        metadata: {},
        execution_time_ms: 1,
      },
      visualization: {
        spec_version: '1.0',
        task: 'detail',
        mark: 'table',
        encodings: {},
        aggregation: null,
        cardinality: { reading_code: 1, reading_value: 1 },
        accessibility_description: 'Table view of 1 result row.',
        alternatives: [],
        rationale: 'Opaque result fields are safest in a table.',
      },
    };

    const html = renderToStaticMarkup(createElement(AnalyticsResultView, { value }));

    expect(html).toContain('<table>');
    expect(html).toContain('reading_code');
    expect(html).toContain('reading_value');
    expect(html).toContain('r-1');
  });

  it('supports a trusted renderer plugin for a visualization mark unknown to the core', () => {
    const unregister = registerVisualizationRenderer('matrix', () => <div>Registered matrix view</div>);
    const value: AnalyticsResult = {
      result: { columns: ['signal'], rows: [{ signal: 8 }], metadata: {}, execution_time_ms: 1 },
      visualization: {
        spec_version: '1.0', task: 'matrix-analysis', mark: 'matrix', encodings: {},
        aggregation: null, cardinality: { signal: 1 },
        accessibility_description: 'A generic matrix view.', alternatives: [], rationale: 'Trusted extension.',
      },
    };
    const html = renderToStaticMarkup(createElement(AnalyticsResultView, { value }));
    unregister();
    expect(html).toContain('Registered matrix view');
  });

  it('renders generic pie and donut specs from runtime encoding fields', () => {
    for (const mark of ['pie', 'donut']) {
      const value: AnalyticsResult = {
        result: {
          columns: [{ id: 'dimension_1' }, { id: 'metric_value' }],
          rows: [
            { dimension_1: 'first', metric_value: 3 },
            { dimension_1: 'second', metric_value: 1 },
          ],
          metadata: {}, execution_time_ms: 1,
        },
        visualization: {
          spec_version: '1.0', task: 'composition', mark,
          encodings: {
            x: { field: 'dimension_1', data_type: 'nominal', title: 'Runtime group' },
            y: { field: 'metric_value', data_type: 'quantitative', title: 'Runtime value' },
          },
          aggregation: 'sum', cardinality: { dimension_1: 2, metric_value: 2 },
          accessibility_description: `${mark} of runtime values`, alternatives: [],
          rationale: 'A generic category composition.',
        },
      };
      const html = renderToStaticMarkup(createElement(AnalyticsResultView, { value }));
      expect(html).toContain('Chart categories');
      expect(html).toContain('Runtime group');
      expect(html).toContain('first');
      expect(html).toContain('25.0%');
      expect(html).toContain('circle');
    }
  });
});
