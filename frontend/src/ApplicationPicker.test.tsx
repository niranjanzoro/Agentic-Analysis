import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { ApplicationPicker, normalizeApplications } from './ApplicationPicker';

describe('runtime application metadata', () => {
  it('normalizes and renders application catalogs with different shapes', () => {
    const catalogs = [
      { applications: [{ id: 'field-notes', name: 'Field Notes', description: 'Observation archive' }] },
      { sources: [{ application_id: 'wave-lab', display_name: 'Wave Lab', summary: 'Acoustic research' }] },
      [{ name: 'Orbit Atlas', description: 'Telemetry index' }],
      { applications: [{ id: 'civic-mobility', title: 'Civic Mobility' }] },
    ];
    const rendered = catalogs.map((catalog) => {
      const applications = normalizeApplications(catalog);
      return renderToStaticMarkup(createElement(ApplicationPicker, {
        applications,
        selectedId: applications[0]?.id ?? '',
        onSelect: () => undefined,
      }));
    });

    expect(rendered[0]).toContain('Field Notes');
    expect(rendered[1]).toContain('Wave Lab');
    expect(rendered[2]).toContain('Orbit Atlas');
    expect(rendered[3]).toContain('Civic Mobility');
  });

  it('distinguishes matching application identifiers discovered on separate servers', () => {
    const markup = renderToStaticMarkup(createElement(ApplicationPicker, {
      applications: [
        { id: 'catalog', name: 'First catalog', server_id: 'source-a' },
        { id: 'catalog', name: 'Second catalog', server_id: 'source-b' },
      ],
      selectedId: 'source-b::catalog',
      onSelect: () => undefined,
    }));
    expect(markup.match(/aria-pressed="true"/g)).toHaveLength(1);
    expect(markup).toContain('Second catalog');
  });
});
