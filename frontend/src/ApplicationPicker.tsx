import type { RegisteredApplication } from './contracts';

interface ApplicationPickerProps {
  applications: RegisteredApplication[];
  selectedId: string;
  onSelect: (application: RegisteredApplication) => void;
}

export function ApplicationPicker({ applications, selectedId, onSelect }: ApplicationPickerProps) {
  if (applications.length === 0) {
    return <p className="empty-applications">Connect a source to discover applications.</p>;
  }
  return (
    <div className="application-list" aria-label="Registered applications">
      {applications.map((application) => {
        const key = applicationKey(application);
        const selected = key === selectedId;
        return (
        <button
          className={`application-option${selected ? ' is-selected' : ''}`}
          type="button"
          key={key}
          aria-pressed={selected}
          onClick={() => onSelect(application)}
        >
          <span className="application-glyph" aria-hidden="true">{initials(application.name)}</span>
          <span className="application-copy">
            <strong>{application.name}</strong>
            <small>{application.description || application.id}</small>
          </span>
          {selected && <span className="selection-dot" aria-hidden="true" />}
        </button>
        );
      })}
    </div>
  );
}

function applicationKey(application: RegisteredApplication): string {
  const serverId = application.server_id;
  return typeof serverId === 'string' ? `${serverId}::${application.id}` : application.id;
}

export function normalizeApplications(payload: unknown): RegisteredApplication[] {
  const source = asRecord(payload);
  const records = Array.isArray(payload)
    ? payload
    : source.applications ?? source.sources ?? source.data ?? [];
  if (!Array.isArray(records)) return [];
  return records.flatMap((value) => {
    const item = asRecord(value);
    const id = stringValue(item.id ?? item.application_id ?? item.name);
    if (!id) return [];
    return [{
      ...item,
      id,
      name: stringValue(item.name ?? item.display_name ?? item.title) || id,
      description: stringValue(item.description ?? item.summary) || undefined,
    }];
  });
}

function initials(value: string): string {
  const words = value.trim().split(/\s+/).filter(Boolean);
  return words.slice(0, 2).map((word) => word[0]?.toUpperCase()).join('') || '•';
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : {};
}

function stringValue(value: unknown): string {
  return typeof value === 'string' ? value.trim() : '';
}
