'use client'

import { motion, useReducedMotion } from 'framer-motion'

const guarantees = [
  {
    label: 'Fail-Closed Pipeline',
    title: 'Errors block — never fail open',
    desc: 'If the local safety classifier times out, crashes, or returns an unexpected format, the proxy blocks the turn rather than letting unscreened text reach a child.',
  },
  {
    label: 'Crisis & Disclosure Escalation',
    title: 'Help lines first, then alerts',
    desc: 'When snflwr.ai recognizes that a child is writing about self-harm, abuse, bullying or predatory contact, they see a fixed message with help lines instead of a model reply. Most safety alerts also reach parents, on the dashboard and, once email is set up, by email.',
  },
  {
    label: 'Topics for the Family',
    title: 'Sex, dating and puberty stay with you',
    desc: 'snflwr.ai doesn’t teach these topics at any age. A child who asks gets a kind reply that points to a parent or another trusted adult, and you get a short note that names the topic, not what your child wrote. No note is sent when a child may need help.',
  },
  {
    label: 'Privacy Controls',
    title: 'Zero telemetry, full data control',
    desc: 'Names, birthdates and emails encrypted, zero cloud accounts, and one-click parental export or hard-delete across chats, incidents, and Study Vault notes.',
  },
  {
    label: 'Verifiable Security Posture',
    title: '5,650+ automated tests & scans',
    desc: 'Every release is verified across Python, Dashboard JS, Playwright E2E, PostgreSQL + Redis integration, CodeQL, Bandit, Trivy, and dependency vulnerability gates.',
  },
]

export default function SafetyGuarantees() {
  const prefersReducedMotion = useReducedMotion()

  return (
    <section
      id="safety"
      className="relative py-28 overflow-hidden border-t border-white/[0.06] scroll-mt-16"
      aria-labelledby="safety-heading"
    >
      <div className="relative z-10 max-w-5xl mx-auto px-6 sm:px-8 lg:px-12">
        <div className="text-center mb-14 max-w-2xl mx-auto">
          <p className="text-xs font-bold uppercase tracking-[0.15em] text-amber-400 mb-4">
            Safety &amp; Privacy Controls
          </p>
          <h2
            id="safety-heading"
            className="text-4xl md:text-5xl font-black tracking-tight text-white mb-5"
          >
            Built for trust, not promises
          </h2>
          <p className="text-white/65 leading-relaxed">
            Safety controls live in the backend proxy and encrypted storage layer — enforced
            mechanically on every request and response.
          </p>
        </div>

        <ul role="list" className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {guarantees.map((item) => (
            <motion.li
              key={item.label}
              initial={false}
              whileHover={prefersReducedMotion ? {} : { y: -3 }}
              transition={{ type: 'spring', stiffness: 300, damping: 24 }}
              className="md:last:odd:col-span-2 p-7 rounded-2xl border border-white/[0.08] bg-white/[0.03] hover:bg-white/[0.05] hover:border-white/[0.14] transition-colors"
            >
              <p className="text-xs font-bold uppercase tracking-[0.12em] text-emerald-400 mb-2">
                {item.label}
              </p>
              <h3 className="text-lg font-bold text-white mb-2 tracking-tight">
                {item.title}
              </h3>
              <p className="text-sm text-white/65 leading-relaxed">{item.desc}</p>
            </motion.li>
          ))}
        </ul>
      </div>
    </section>
  )
}
