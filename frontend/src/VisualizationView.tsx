import type { ComponentType } from 'react';
import type { AnalyticsResult, QueryResult, VisualizationSpec } from './contracts';

interface VisualizationViewProps {
  result: QueryResult;
  spec: VisualizationSpec;
}

interface PlotPoint {
  label: string;
  value: number;
  xValue: number | null;
}

interface PieSlice {
  label: string;
  value: number;
  fraction: number;
}

export interface VisualizationRendererProps {
  result: QueryResult;
  spec: VisualizationSpec;
}

const rendererRegistry = new Map<string, ComponentType<VisualizationRendererProps>>();

/** Register trusted, build-time renderers; runtime data can select a registered key only. */
export function registerVisualizationRenderer(
  mark: string,
  renderer: ComponentType<VisualizationRendererProps>,
): () => void {
  const normalized = mark.trim();
  if (!normalized) throw new Error('Visualization renderer keys cannot be empty.');
  rendererRegistry.set(normalized, renderer);
  return () => {
    if (rendererRegistry.get(normalized) === renderer) rendererRegistry.delete(normalized);
  };
}

const width = 720;
const height = 360;
const left = 48;
const right = 18;
const top = 24;
const bottom = 64;

export function VisualizationView({ result, spec }: VisualizationViewProps) {
  const RegisteredRenderer = rendererRegistry.get(spec.mark);
  if (RegisteredRenderer) return <RegisteredRenderer result={result} spec={spec} />;

  if (spec.mark === 'number') {
    const field = spec.encodings.y?.field;
    const value = field ? result.rows[0]?.[field] : undefined;
    return (
      <section aria-label={spec.accessibility_description}>
        <p>{spec.encodings.y?.title ?? 'Value'}</p>
        <output>{formatValue(value)}</output>
      </section>
    );
  }

  if (spec.mark === 'pie' || spec.mark === 'donut') {
    const slices = makeSlices(result, spec);
    if (slices.length > 0) return <PieChart spec={spec} slices={slices} />;
  }

  if (spec.mark === 'bar' || spec.mark === 'line' || spec.mark === 'scatter') {
    const points = makePoints(result, spec);
    if (points.length > 0) return <Chart spec={spec} points={points} />;
  }

  return <ResultTable result={result} />;
}

export function AnalyticsResultView({ value }: { value: AnalyticsResult }) {
  return <VisualizationView result={value.result} spec={value.visualization} />;
}

function makePoints(result: QueryResult, spec: VisualizationSpec): PlotPoint[] {
  const xField = spec.encodings.x?.field;
  const yField = spec.encodings.y?.field;
  if (!xField || !yField) return [];
  const points = result.rows.flatMap((row) => {
    const raw = row[yField];
    if (raw === null || raw === undefined || raw === '') return [];
    const value = typeof raw === 'number' ? raw : Number(raw);
    if (!Number.isFinite(value)) return [];
    const rawX = row[xField];
    const xValue = typeof rawX === 'number' ? rawX : Number(rawX);
    return [{
      label: formatValue(rawX),
      value,
      xValue: spec.encodings.x?.data_type === 'quantitative' && Number.isFinite(xValue)
        ? xValue
        : null,
    }];
  });
  if (spec.encodings.x?.data_type === 'temporal') {
    points.sort((first, second) => first.label.localeCompare(second.label));
  }
  return points;
}

function Chart({ spec, points }: { spec: VisualizationSpec; points: PlotPoint[] }) {
  const plotWidth = width - left - right;
  const plotHeight = height - top - bottom;
  const low = Math.min(0, ...points.map((point) => point.value));
  const high = Math.max(0, ...points.map((point) => point.value));
  const range = high - low || 1;
  const yPosition = (value: number) => top + ((high - value) / range) * plotHeight;
  const baseline = yPosition(0);
  const slot = plotWidth / points.length;
  const scatterValues = points.flatMap((point) => point.xValue === null ? [] : [point.xValue]);
  const xLow = Math.min(...scatterValues);
  const xHigh = Math.max(...scatterValues);
  const xRange = xHigh - xLow || 1;
  const coordinates = points.map((point, index) => ({
    x: point.xValue === null
      ? left + slot * (index + 0.5)
      : left + ((point.xValue - xLow) / xRange) * plotWidth,
    y: yPosition(point.value),
  }));
  const labelStep = Math.max(1, Math.ceil(points.length / 8));
  const description = spec.accessibility_description;

  return (
    <figure>
      <svg
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label={description}
        className="analytics-chart"
      >
        <title>{description}</title>
        <desc>{spec.rationale}</desc>
        <line x1={left} y1={baseline} x2={width - right} y2={baseline} stroke="currentColor" />
        {spec.mark === 'bar' && points.map((point, index) => {
          const position = coordinates[index];
          const valueY = yPosition(point.value);
          return (
            <rect
              key={`${point.label}-${index}`}
              x={position.x - slot * 0.32}
              y={Math.min(baseline, valueY)}
              width={slot * 0.64}
              height={Math.max(1, Math.abs(baseline - valueY))}
              fill="currentColor"
              opacity="0.72"
            />
          );
        })}
        {spec.mark === 'line' && (
          <polyline
            points={coordinates.map(({ x, y }) => `${x},${y}`).join(' ')}
            fill="none"
            stroke="currentColor"
            strokeWidth="3"
          />
        )}
        {spec.mark === 'scatter' && coordinates.map(({ x, y }, index) => (
          <circle key={`${points[index].label}-${index}`} cx={x} cy={y} r="5" fill="currentColor" />
        ))}
        {points.map((point, index) => index % labelStep === 0 && (
          <text key={`${point.label}-label-${index}`} x={coordinates[index].x} y={height - 22} textAnchor="middle">
            {clipLabel(point.label)}
          </text>
        ))}
        <text x={left} y={height - 4}>{spec.encodings.x?.title ?? ''}</text>
        <text x={left} y={top - 6}>{spec.encodings.y?.title ?? ''}</text>
      </svg>
      <figcaption>{description}</figcaption>
    </figure>
  );
}

function makeSlices(result: QueryResult, spec: VisualizationSpec): PieSlice[] {
  const dimension = spec.encodings.x?.field;
  const measure = spec.encodings.y?.field;
  if (!dimension || !measure) return [];
  const values = result.rows.flatMap((row) => {
    const raw = row[measure];
    const value = typeof raw === 'number' ? raw : Number(raw);
    const label = row[dimension];
    if (!Number.isFinite(value) || value < 0 || label === null || label === undefined) return [];
    return [{ label: formatValue(label), value }];
  });
  const total = values.reduce((sum, item) => sum + item.value, 0);
  if (values.length === 0 || total <= 0) return [];
  return values.map((item) => ({ ...item, fraction: item.value / total }));
}

function PieChart({ spec, slices }: { spec: VisualizationSpec; slices: PieSlice[] }) {
  const radius = 60;
  const circumference = 2 * Math.PI * radius;
  let offset = 0;
  return (
    <figure className="analytics-pie">
      <svg viewBox="0 0 200 200" role="img" aria-label={spec.accessibility_description}>
        <title>{spec.accessibility_description}</title>
        {slices.map((slice, index) => {
          const length = slice.fraction * circumference;
          const circle = (
            <circle
              key={`${slice.label}-${index}`}
              cx="100" cy="100" r={radius}
              fill="none"
              stroke={`var(--chart-color-${(index % 6) + 1})`}
              strokeWidth={spec.mark === 'donut' ? 38 : radius * 2}
              strokeDasharray={`${length} ${circumference - length}`}
              strokeDashoffset={-offset}
              transform="rotate(-90 100 100)"
            />
          );
          offset += length;
          return circle;
        })}
        {spec.mark === 'donut' && <circle cx="100" cy="100" r="37" fill="var(--surface, white)" />}
      </svg>
      <ul aria-label={spec.encodings.x?.title ? `Chart categories: ${spec.encodings.x.title}` : 'Chart categories'}>
        {slices.map((slice, index) => (
          <li key={`${slice.label}-legend-${index}`}>
            <span style={{ backgroundColor: `var(--chart-color-${(index % 6) + 1})` }} />
            <strong>{slice.label}</strong> {formatValue(slice.value)} ({(slice.fraction * 100).toFixed(1)}%)
          </li>
        ))}
      </ul>
      <figcaption>{spec.encodings.x?.title ? `${spec.accessibility_description} · ${spec.encodings.x.title}` : spec.accessibility_description}</figcaption>
    </figure>
  );
}

function ResultTable({ result }: { result: QueryResult }) {
  const columns = result.columns.map(columnId);
  const resolved = columns.length > 0 ? columns : Object.keys(result.rows[0] ?? {});
  if (result.rows.length === 0) return <p>No data rows were returned.</p>;
  return (
    <div className="analytics-table-wrap">
      <table>
        <thead><tr>{resolved.map((column) => <th key={column} scope="col">{column}</th>)}</tr></thead>
        <tbody>{result.rows.map((row, index) => (
          <tr key={index}>{resolved.map((column) => <td key={column}>{formatValue(row[column])}</td>)}</tr>
        ))}</tbody>
      </table>
    </div>
  );
}

function columnId(value: unknown): string {
  if (typeof value === 'string') return value;
  if (value && typeof value === 'object') {
    const record = value as Record<string, unknown>;
    const id = record.id ?? record.name;
    if (typeof id === 'string') return id;
  }
  return '';
}

function formatValue(value: unknown): string {
  if (value === null || value === undefined) return '—';
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}

function clipLabel(label: string): string {
  return label.length > 12 ? `${label.slice(0, 11)}…` : label;
}
