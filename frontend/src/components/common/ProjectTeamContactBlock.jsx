import React from 'react';
import { CONTACT_CONFIG } from '../../config/contact';

export default function ProjectTeamContactBlock() {
  return (
    <div className="p-4 rounded-2xl bg-slate-50 dark:bg-slate-800/60 border border-slate-200 dark:border-slate-700 text-xs space-y-1.5">
      <p>
        <strong>Team email:</strong>{' '}
        {CONTACT_CONFIG.emails.map((email, idx) => (
          <React.Fragment key={email}>
            {idx > 0 && ', '}
            <a href={`mailto:${email}`} className="text-[var(--accent-text)] underline break-all">
              {email}
            </a>
          </React.Fragment>
        ))}
      </p>
      <p>
        <strong>Team phone:</strong>{' '}
        {CONTACT_CONFIG.phones.map((phone, idx) => (
          <React.Fragment key={phone.href}>
            {idx > 0 && ', '}
            <a href={phone.href} className="text-[var(--accent-text)] underline">
              {phone.display}
            </a>
          </React.Fragment>
        ))}
      </p>
      <p>
        <strong>Campus address:</strong> {CONTACT_CONFIG.address}
      </p>
      <p className="text-slate-500 dark:text-slate-400 pt-1">{CONTACT_CONFIG.notice}</p>
    </div>
  );
}
