import {useEffect, useRef, useState} from 'react';
import {CURRENT_VERSION, RELEASES} from './releases';
import type {Release} from './releases';

export function ReleaseHistory({releases = RELEASES}: {releases?: readonly Release[]}) {
    const [query, setQuery] = useState('');
    const search = useRef<HTMLInputElement>(null);
    const timeline = useRef<HTMLDivElement>(null);
    const dateLabel = (date: string) => new Intl.DateTimeFormat(undefined, {dateStyle: 'long', timeZone: 'UTC'}).format(new Date(`${date}T12:00:00Z`));
    const terms = query.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean);
    const groups = new Map<string, Release[]>();
    for (const release of releases) {
        const text = [release.version, release.date, dateLabel(release.date), release.title, ...release.changes].join(' ').toLocaleLowerCase();
        if (terms.every(term => text.includes(term))) groups.set(release.date, [...(groups.get(release.date) || []), release]);
    }
    const dates = [...groups.keys()].sort().reverse();
    useEffect(() => {
        const find = (event: KeyboardEvent) => {
            if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'f') {
                event.preventDefault(); event.stopPropagation(); search.current?.focus(); search.current?.select();
            } else if (event.key === 'Escape' && query) {
                event.preventDefault(); event.stopPropagation(); setQuery(''); search.current?.focus();
            }
        };
        document.addEventListener('keydown', find, true);
        return () => document.removeEventListener('keydown', find, true);
    }, [query]);
    return <div className="release-history">
        <div className="release-channel"><span>MakeProject</span><span>Installed {CURRENT_VERSION}</span></div>
        <p className="dialog-intro">Features and fixes, newest first.</p>
        <div className="release-search"><input ref={search} type="search" aria-label="Search release notes" placeholder="Search changes, versions or dates" value={query} onChange={event => {setQuery(event.target.value); if (timeline.current) timeline.current.scrollTop = 0;}} />{query && <button className="text-button" onClick={() => {setQuery(''); search.current?.focus();}}>Clear</button>}</div>
        {dates.length > 0 && <nav className="release-dates" aria-label="Jump to release date">{dates.map(date => <button className="text-button" key={date} onClick={() => timeline.current?.querySelector(`#release-date-${date}`)?.scrollIntoView({block: 'start'})}>{dateLabel(date)}</button>)}</nav>}
        <div ref={timeline} className="release-timeline" aria-label="Release history" tabIndex={0}>
            {dates.map(date => <section className="release-date-group" key={date} aria-labelledby={`release-date-${date}`}>
                <h3 className="release-date" id={`release-date-${date}`}><time dateTime={date}>{dateLabel(date)}</time></h3>
                {groups.get(date)!.map(release => <article className="release-entry" key={release.version} aria-label={`Version ${release.version}`}>
                    <header><h3>{release.title}</h3><span className="release-version">{release.version}</span>{release.version === CURRENT_VERSION && <span className="release-current">Current</span>}</header>
                    <ul>{release.changes.map(change => <li key={change}>{change}</li>)}</ul>
                </article>)}
            </section>)}
            {!dates.length && <p className="release-empty" role="status">No changes match “{query}”.</p>}
        </div>
        <p className="release-status">Check for updates from Help or Settings. Release notes are available offline.</p>
    </div>;
}
