interface ConflictItem {
    path: string;
    existingPath?: string;
    existingKind: 'file' | 'folder';
    incomingKind: 'file' | 'folder';
    canOverwrite: boolean;
    incomingDuplicate?: boolean;
}

interface ConflictOption<T> {
    value: T;
    label: string;
}

export function ConflictChoices<T extends 'overwrite' | 'keep-both' | 'skip'>({
    conflicts, choices, onChange, options, bulkOptions, disabled = false,
}: {
    conflicts: readonly ConflictItem[];
    choices: Record<string, T>;
    onChange: (choices: Record<string, T>) => void;
    options: readonly ConflictOption<T>[];
    bulkOptions: readonly ConflictOption<T>[];
    disabled?: boolean;
}) {
    return <>
        <div className="conflict-bulk"><span>Apply to all</span>{bulkOptions.map(option => <button key={option.value}
            className="text-button" disabled={disabled || option.value === 'overwrite' && conflicts.some(item => !item.canOverwrite)}
            onClick={() => onChange(Object.fromEntries(conflicts.map(item => [item.path, option.value])))}>{option.label}</button>)}</div>
        <div className="conflict-list">{conflicts.map(item => <label className="conflict-row" key={item.path}>
            <span><strong>{item.path}</strong><small>{item.incomingDuplicate ? 'Multiple incoming items use this name' : item.existingPath && item.existingPath !== item.path
                ? `Already exists as ${item.existingPath}`
                : item.existingKind === item.incomingKind ? `Existing ${item.existingKind}` : `An existing ${item.existingKind} has this name`}</small></span>
            <select aria-label={`Action for ${item.path}`} disabled={disabled} value={choices[item.path] || ''}
                onChange={event => onChange({...choices, [item.path]: event.target.value as T})}>
                <option value="" disabled>Choose…</option>
                {options.filter(option => option.value !== 'overwrite' || item.canOverwrite).map(option =>
                    <option key={option.value} value={option.value}>{option.label}</option>)}
            </select>
        </label>)}</div>
    </>;
}
