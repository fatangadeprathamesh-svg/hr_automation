import React, { useState, useEffect } from 'react';
import { Mail, Phone, MapPin, Send, CheckCircle2, Info } from 'lucide-react';
import LegalLayout from './LegalLayout';
import { CONTACT_CONFIG } from '../../config/contact';
import { getCurrentPersona, isAuthenticated } from '../../api';

export default function ContactPage() {
  const [submitted, setSubmitted] = useState(false);

  const getInitialIdentity = () => {
    if (!isAuthenticated()) {
      return { name: '', email: '' };
    }
    const persona = getCurrentPersona();
    return {
      name: persona?.name || '',
      email: persona?.email || '',
    };
  };

  const [formData, setFormData] = useState(() => {
    const identity = getInitialIdentity();
    return {
      name: identity.name,
      email: identity.email,
      subject: 'Feedback / Inquiry regarding HR Audit Prototype',
      message: '',
    };
  });

  // Clear prefilled identity fields immediately on logout
  useEffect(() => {
    function handleAuthCleared() {
      setFormData((prev) => ({
        ...prev,
        name: '',
        email: '',
      }));
    }
    function handleStorage(e) {
      if (e.key === 'hr_auth_token' || e.key === 'hr_current_persona' || e.key === null) {
        if (!isAuthenticated()) {
          handleAuthCleared();
        }
      }
    }
    window.addEventListener('hr_auth_logout', handleAuthCleared);
    window.addEventListener('storage', handleStorage);
    return () => {
      window.removeEventListener('hr_auth_logout', handleAuthCleared);
      window.removeEventListener('storage', handleStorage);
    };
  }, []);

  function handleSubmit(e) {
    e.preventDefault();
    setSubmitted(true);
  }

  return (
    <LegalLayout
      title="Contact &amp; Project Team"
      subtitle="Reach out for technical feedback, prototype inquiries, or data-correction and deletion requests."
    >
      <div className="grid grid-cols-1 md:grid-cols-2 gap-8">
        {/* Left: Project Team Contact Details */}
        <div className="space-y-6">
          <div>
            <h2 className="text-lg font-bold text-slate-900 dark:text-white mb-2">
              {CONTACT_CONFIG.teamLabel}
            </h2>
            <p className="text-xs text-slate-600 dark:text-slate-300 leading-relaxed">
              Reach out to the student project team at {CONTACT_CONFIG.institutionName} for prototype
              questions, data-correction, or deletion requests.
            </p>
          </div>

          <div className="space-y-4 text-xs">
            <div className="p-4 rounded-2xl bg-slate-50 dark:bg-slate-800/60 border border-slate-200 dark:border-slate-700 flex items-start gap-3">
              <Mail className="w-4 h-4 text-[var(--accent-text)] shrink-0 mt-0.5" />
              <div className="space-y-1">
                <strong className="block text-slate-900 dark:text-white font-semibold">Team email:</strong>
                {CONTACT_CONFIG.emails.map((email) => (
                  <a
                    key={email}
                    href={`mailto:${email}`}
                    className="block text-[var(--accent-text)] underline break-all"
                  >
                    {email}
                  </a>
                ))}
              </div>
            </div>

            <div className="p-4 rounded-2xl bg-slate-50 dark:bg-slate-800/60 border border-slate-200 dark:border-slate-700 flex items-start gap-3">
              <Phone className="w-4 h-4 text-[var(--accent-text)] shrink-0 mt-0.5" />
              <div className="space-y-1">
                <strong className="block text-slate-900 dark:text-white font-semibold">Team phone:</strong>
                {CONTACT_CONFIG.phones.map((phone) => (
                  <a
                    key={phone.href}
                    href={phone.href}
                    className="block text-slate-700 dark:text-slate-300 hover:text-[var(--accent-text)] underline"
                  >
                    {phone.display}
                  </a>
                ))}
              </div>
            </div>

            <div className="p-4 rounded-2xl bg-slate-50 dark:bg-slate-800/60 border border-slate-200 dark:border-slate-700 flex items-start gap-3">
              <MapPin className="w-4 h-4 text-[var(--accent-text)] shrink-0 mt-0.5" />
              <div>
                <strong className="block text-slate-900 dark:text-white font-semibold">Campus address:</strong>
                <span className="text-slate-700 dark:text-slate-300 leading-relaxed block mt-0.5">
                  {CONTACT_CONFIG.address}
                </span>
              </div>
            </div>

            <div className="p-4 rounded-2xl bg-[var(--accent-bg-subtle)] border border-[var(--accent-border-subtle)] flex items-start gap-3">
              <Info className="w-4 h-4 text-[var(--accent-text)] shrink-0 mt-0.5" />
              <div className="text-[11px] text-slate-700 dark:text-slate-300 leading-relaxed">
                {CONTACT_CONFIG.notice}
              </div>
            </div>
          </div>
        </div>

        {/* Right: Interactive Message Form */}
        <div className="p-6 rounded-3xl bg-slate-50/80 dark:bg-slate-800/40 border border-slate-200 dark:border-slate-700/80">
          <h3 className="text-sm font-bold text-slate-900 dark:text-white mb-1">
            Send Feedback or Inquire
          </h3>
          <p className="text-xs text-slate-500 dark:text-slate-400 mb-4">
            Directly test the grievance ticketing intake channel for this prototype.
          </p>

          {submitted ? (
            <div className="p-6 rounded-2xl bg-emerald-50 dark:bg-emerald-950/40 border border-emerald-200 dark:border-emerald-800 text-center animate-in zoom-in-95 duration-200">
              <CheckCircle2 className="w-8 h-8 text-emerald-500 mx-auto mb-2" />
              <h4 className="text-sm font-bold text-emerald-800 dark:text-emerald-200">
                Message Received (Simulated)
              </h4>
              <p className="text-xs text-emerald-700 dark:text-emerald-300 mt-1 leading-relaxed">
                Thank you! Your simulated inquiry has been logged with ticket reference <code>GRV-{Date.now().toString().slice(-6)}</code>.
              </p>
              <button
                type="button"
                onClick={() => setSubmitted(false)}
                className="mt-4 px-4 py-1.5 text-xs font-semibold rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white"
              >
                Send another message
              </button>
            </div>
          ) : (
            <form onSubmit={handleSubmit} className="space-y-3.5 text-xs">
              <div>
                <label className="block font-semibold text-slate-700 dark:text-slate-300 mb-1">Your Name</label>
                <input
                  type="text"
                  required
                  value={formData.name}
                  onChange={(e) => setFormData({ ...formData, name: e.target.value })}
                  className="w-full px-3 py-2 rounded-xl border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-slate-900 dark:text-white focus:border-[var(--accent)] focus:ring-2 focus:ring-[var(--accent)]/20 focus:outline-none"
                />
              </div>

              <div>
                <label className="block font-semibold text-slate-700 dark:text-slate-300 mb-1">Your Email</label>
                <input
                  type="email"
                  required
                  value={formData.email}
                  onChange={(e) => setFormData({ ...formData, email: e.target.value })}
                  className="w-full px-3 py-2 rounded-xl border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-slate-900 dark:text-white focus:border-[var(--accent)] focus:ring-2 focus:ring-[var(--accent)]/20 focus:outline-none"
                />
              </div>

              <div>
                <label className="block font-semibold text-slate-700 dark:text-slate-300 mb-1">Subject</label>
                <input
                  type="text"
                  required
                  value={formData.subject}
                  onChange={(e) => setFormData({ ...formData, subject: e.target.value })}
                  className="w-full px-3 py-2 rounded-xl border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-slate-900 dark:text-white focus:border-[var(--accent)] focus:ring-2 focus:ring-[var(--accent)]/20 focus:outline-none"
                />
              </div>

              <div>
                <label className="block font-semibold text-slate-700 dark:text-slate-300 mb-1">Message / Request</label>
                <textarea
                  rows={4}
                  required
                  placeholder="Describe your inquiry, data correction request, or evaluation feedback..."
                  value={formData.message}
                  onChange={(e) => setFormData({ ...formData, message: e.target.value })}
                  className="w-full px-3 py-2 rounded-xl border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-slate-900 dark:text-white focus:border-[var(--accent)] focus:ring-2 focus:ring-[var(--accent)]/20 focus:outline-none"
                />
              </div>

              <button
                type="submit"
                className="btn-accent w-full py-2.5 px-4 rounded-xl text-xs font-bold shadow-md transition-all flex items-center justify-center gap-1.5 focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus-visible:outline-none"
              >
                <Send className="w-3.5 h-3.5" />
                Submit Inquiry
              </button>
            </form>
          )}
        </div>
      </div>
    </LegalLayout>
  );
}
