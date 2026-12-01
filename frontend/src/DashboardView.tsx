import type { AnalyticsResult, DashboardSpec } from './contracts';
import { VisualizationView } from './VisualizationView';
import './dashboard.css';

interface DashboardViewProps {
  dashboard: DashboardSpec;
  results: Record<string, AnalyticsResult>;
}

export function DashboardView({ dashboard, results }: DashboardViewProps) {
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
          gridTemplateColumns: `repeat(${dashboard.grid_columns}, minmax(0, 1fr))`,
        }}
      >
        {dashboard.widgets.map((widget) => {
          const analysis = results[widget.artifact_id];
          return (
            <article
              key={widget.widget_id}
              aria-labelledby={`${widget.widget_id}-title`}
              style={{
                gridColumn: `${widget.position.column + 1} / span ${widget.position.column_span}`,
                gridRow: widget.position.row + 1,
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
