import type { AnalyticsResult, DashboardSpec } from './contracts';
import { VisualizationView } from './VisualizationView';
import './dashboard.css';

interface DashboardViewProps {
  dashboard: DashboardSpec;
  results: Record<string, AnalyticsResult>;
}

export function DashboardView({ dashboard, results }: DashboardViewProps) {
  const gridColumns = Math.max(1, dashboard.grid_columns);
  return (
    <section className="dashboard-view">
      <header>
        <h1>{dashboard.title}</h1>
        <p>{dashboard.purpose}</p>
      </header>
      <section
        aria-label={dashboard.title}
        className="analytics-dashboard-grid"
        style={{
          display: 'grid',
          gap: '1rem',
          gridTemplateColumns: `repeat(${gridColumns}, minmax(0, 1fr))`,
        }}
      >
        {dashboard.widgets.map((widget) => {
          const analysis = results[widget.artifact_id];
          const colStart = Math.min(gridColumns, Math.max(1, widget.position.column + 1));
          const colSpan = Math.min(gridColumns - colStart + 1, Math.max(1, widget.position.column_span));
          return (
            <article
              key={widget.widget_id}
              aria-labelledby={`${widget.widget_id}-title`}
              style={{
                gridColumn: `${colStart} / span ${colSpan}`,
                gridRow: Math.max(1, widget.position.row + 1),
              }}
            >
              <h2 id={`${widget.widget_id}-title`}>{widget.title}</h2>
              {widget.semantic_metadata.description && (
                <p>{widget.semantic_metadata.description}</p>
              )}
              {Object.entries(widget.semantic_metadata.units).map(([field, unit]) => (
                <p key={field}>{field}: {unit}</p>
              ))}
              {analysis ? (
                <VisualizationView
                  result={analysis.result}
                  spec={widget.visualization}
                />
              ) : (
                <p role="status">This result is unavailable.</p>
              )}
            </article>
          );
        })}
      </section>
    </section>
  );
}
