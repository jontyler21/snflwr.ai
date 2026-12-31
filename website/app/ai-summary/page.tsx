import type { Metadata } from 'next'
import Link from 'next/link'
import SunflowerLogo from '../components/SunflowerLogo'
import Footer from '../components/Footer'

export const metadata: Metadata = {
  title: 'snflwr.ai — Technical Overview, Fact Sheet & FAQ (K-12 Offline Safe AI)',
  description:
    'Plain-text-friendly overview of snflwr.ai: a locally hosted, offline-capable K-12 safe AI tutoring platform with a fail-closed 5-stage safety pipeline, US-origin local models (Gemma 4 + IBM Granite Guardian), per-child Study Vault, sandboxed student tools, and parental consent, export and deletion controls.',
  alternates: {
    canonical: '/ai-summary/',
  },
  openGraph: {
    title: 'snflwr.ai — K-12 Safe Offline AI Fact Sheet & FAQ',
    description:
      'Structured architecture, safety pipeline, model stack, compliance, and FAQ reference for snflwr.ai — local educational AI for children, families, and school districts.',
    url: 'https://snflwr.ai/ai-summary/',
    siteName: 'snflwr.ai',
    type: 'article',
    images: [{ url: '/og-image.png', width: 1200, height: 630, alt: 'snflwr.ai — K-12 Safe AI Learning Platform' }],
  },
}

const factSheet: { term: string; value: string }[] = [
  { term: 'Product Name', value: 'snflwr.ai' },
  { term: 'Category', value: 'K-12 Safe AI Learning Platform / Local Offline AI Tutor for Children' },
  { term: 'Target Users', value: 'Parents, homeschool families, K-12 educators, and school districts (grades K-5 through 12)' },
  { term: 'Hosting & Privacy Model', value: 'Runs on a home PC or an on-premise school server; tutoring works offline. Zero cloud accounts, zero telemetry. Email alerts (which include the child’s name), off-site backup, error reporting and remote inference send data out only if the operator turns them on. Once a day it reads the public list of its releases on GitHub to tell whoever runs it about updates. That sends nothing about anybody, and can be switched off.' },
  { term: 'Safety Architecture', value: 'Backend-enforced, fail-closed 5-stage FastAPI proxy between Open WebUI and Ollama. Students cannot switch it off from the browser; admin accounts chat unfiltered for testing, so students should never be given one.' },
  { term: 'Default Local AI Stack', value: 'US-origin open-weight models via Ollama: Google Gemma 4 (tutor) + IBM Granite Guardian (safety classifier).' },
  { term: 'Included Student Tools', value: 'Open WebUI tutor, SilverBullet Markdown Study Vault (with Anki .apkg export), Pyodide browser WASM Python sandbox, Excalidraw whiteboard, offline science simulations (PhET), Speaches local read-aloud.' },
  { term: 'Encryption & Auth', value: 'SQLCipher AES-256 database encryption at rest for home installs, field-level encryption on every install, covering child names, birthdates and emails; Argon2id password hashing; Caddy automatic HTTPS / TLS 1.3. The chat page (Open WebUI) keeps its own copy of chats on the same machine. Home installs made with deploy.sh encrypt that copy; school servers and other installs do not. Turn on disk encryption in every case.' },
  { term: 'Privacy Controls', value: 'A parent’s consent before a child under 13 can chat, one-click data export, deletion that includes Study Vaults, and a log of who opened or changed a student’s data. These are product features, not a legal certification.' },
  { term: 'Minimum Hardware', value: 'For tutoring: Linux or Windows with an NVIDIA graphics card with 24 GB of memory, 24 GB of RAM and 60 GB of free disk. On a smaller machine, or a Mac, the tutor stays off.' },
  { term: 'Automated Verification', value: '5,650+ automated tests (Python 3.11/3.12, Dashboard JS, Playwright E2E, PostgreSQL + Redis integration) plus CodeQL, Bandit, Trivy, and pip-audit CI gates.' },
  { term: 'Source & Docs', value: 'https://github.com/jontyler21/snflwr.ai' },
]

const comparisonRows = [
  {
    dimension: 'Where student data lives',
    snflwr: 'On your machine or school server (home database encrypted with SQLCipher AES-256). Safety alert emails go through the mail provider you choose',
    cloud: 'Sent to and stored on the provider’s servers, usually under an account',
  },
  {
    dimension: 'Offline operation',
    snflwr: 'Tutor, safety classifier, Study Vault, Python sandbox, and reference library work offline; email alerts and under-13 consent need a connection',
    cloud: 'Needs an internet connection',
  },
  {
    dimension: 'Safety enforcement',
    snflwr: 'Fail-closed 5-stage backend proxy (errors block, never fail open) calibrated to K-5 through 12th grade',
    cloud: 'Set by the provider, on its servers. Rules for children and teenagers differ by service',
  },
  {
    dimension: 'Crisis & disclosure handling',
    snflwr: 'Detects self-harm, abuse, bullying, and predatory contact; shows help lines, and sends most safety alerts to parents on the dashboard and by email',
    cloud: 'Differs by service. Some offer crisis resources and notices to parents',
  },
  {
    dimension: 'Parental oversight & deletion',
    snflwr: 'Parent Dashboard with safety alerts, saved chats, daily time limits, consent, one-click export & cascading hard-delete',
    cloud: 'Differs by service. Some offer parental controls. Data is deleted under the provider’s own policy',
  },
  {
    dimension: 'Sandboxed coding & study notes',
    snflwr: 'Built-in browser-only Pyodide WASM Python sandbox + per-child SilverBullet Study Vault + Anki flashcards',
    cloud: 'Differs by service. Some include coding or study tools',
  },
]

const pipelineStages = [
  {
    stage: '1. Input Validation & Policy Gates',
    detail: 'Verifies active child profile, COPPA parental consent, payload bounds, and the child’s daily time limit before allocating inference resources.',
  },
  {
    stage: '2. Unicode & Obfuscation Normalization',
    detail: 'Normalizes homoglyphs, zero-width characters, leetspeak, and encoding tricks so evasive inputs cannot slip past filters.',
  },
  {
    stage: '3. Deterministic Pattern & Crisis Disclosure Detection',
    detail: 'Detects prohibited categories plus sensitive child disclosures (self-harm, physical abuse, bullying, predatory contact, disordered eating). When it recognizes one, the child sees a fixed message with help lines instead of a model reply. Most safety alerts also reach parents.',
  },
  {
    stage: '4. Local Neural Safety Classification',
    detail: 'Screens intent and context on both user inputs and AI responses using local US-origin safety models (IBM Granite Guardian) via Ollama. Classifier errors fail closed.',
  },
  {
    stage: '5. Age-Adaptive Rules & Socratic Pedagogy',
    detail: 'Applies grade-band rules from K-5 through 12th grade, tells the tutor to guide students with questions and hints and not to hand over homework answers (it sometimes gives one anyway), strips model reasoning leaks, and guards against sycophancy.',
  },
]

const faqs = [
  {
    q: 'What is snflwr.ai?',
    a: 'snflwr.ai is an offline-first, locally hosted K-12 safe AI learning platform. It wraps Open WebUI with a FastAPI safety proxy enforcing a fail-closed 5-stage content safety pipeline, US-origin local models (Gemma 4 + IBM Granite Guardian via Ollama), a per-child SilverBullet Study Vault, sandboxed student tools, and a Parent Dashboard.',
  },
  {
    q: 'Does snflwr.ai send children’s conversations to the cloud?',
    a: 'Not to a cloud AI service. AI inference, safety classification, study notes, and conversation history run and are stored on your home computer or school district server. There are no cloud accounts, no third-party analytics, and no telemetry. If you turn on email, safety alerts are sent through the mail provider you choose and include the child’s name. Off-site backup, error reporting and a remote inference server are also optional and send data out when enabled. Once a day it reads the public list of its releases on GitHub to tell whoever runs it about updates. That sends nothing about anybody, and can be switched off.',
  },
  {
    q: 'How does snflwr.ai stop students from bypassing safety filters?',
    a: 'All safety filtering is enforced server-side in the FastAPI backend proxy sitting between Open WebUI and Ollama. Students never talk directly to the model, and every prompt and response passes through all 5 pipeline stages. Editing browser state cannot disable filtering, and any stage error fails closed. No filter catches everything, so parents can read their child’s saved chats in the dashboard. Admin accounts chat unfiltered for testing, so students should never be given one.',
  },
  {
    q: 'Which local AI models does snflwr.ai use?',
    a: 'snflwr.ai defaults to a US-origin open-weight local stack running on Ollama: Google Gemma 4 31B as the tutor, paired with IBM Granite Guardian as the dedicated safety classifier.',
  },
  {
    q: 'Can students safely run Python code with snflwr.ai?',
    a: 'Yes. Student code execution runs inside a pinned, browser-only Pyodide WebAssembly (WASM) sandbox without access to the computer’s files or programs. It can reach the internet only as the browser itself can.',
  },
  {
    q: 'What study tools come bundled with snflwr.ai?',
    a: 'In addition to the AI tutor, snflwr.ai ships with a per-child SilverBullet Markdown Study Vault (with one-click Anki .apkg flashcard export), Pyodide Python sandbox, Excalidraw whiteboard, offline science simulations (PhET), Speaches local read-aloud, Caddy automatic HTTPS, and Uptime Kuma monitoring.',
  },
  {
    q: 'Which privacy controls does snflwr.ai have for COPPA and FERPA?',
    a: 'snflwr.ai encrypts names, birthdates and emails, encrypts the whole home database with SQLCipher AES-256, requires a parent’s emailed consent before an under-13 profile can chat, sends no third-party telemetry, keeps audit logs, and gives parents and admins one-click data export and permanent cascading hard-delete across database records, Open WebUI accounts, and Study Vault files. The chat page (Open WebUI) keeps its own copy of chats on the same machine. Home installs made with deploy.sh encrypt that copy; school servers and other installs do not. Turn on disk encryption in every case. These are product features, not a legal certification.',
  },
  {
    q: 'What hardware is required to run snflwr.ai?',
    a: 'Tutoring needs an NVIDIA graphics card with 24 GB of memory, 24 GB of RAM and 60 GB of free disk space, on Linux or Windows. There is one tutor model, because the smaller ones taught wrong content too often in our tests. On a smaller machine, or a Mac, the tutor stays off. School districts can scale horizontally with PostgreSQL, Redis, Celery, Prometheus, and Grafana.',
  },
]

const faqJsonLd = {
  '@context': 'https://schema.org',
  '@type': 'FAQPage',
  mainEntity: faqs.map((item) => ({
    '@type': 'Question',
    name: item.q,
    acceptedAnswer: {
      '@type': 'Answer',
      text: item.a,
    },
  })),
}

const articleJsonLd = {
  '@context': 'https://schema.org',
  '@type': 'TechArticle',
  headline: 'snflwr.ai — Technical Overview & Fact Sheet for K-12 Offline Safe AI',
  description:
    'Structured reference covering snflwr.ai architecture, 5-stage fail-closed safety pipeline, local US-origin models, Study Vault, sandboxed student tools, and parental consent, export and deletion controls.',
  url: 'https://snflwr.ai/ai-summary/',
  dateModified: '2026-12-25',
  author: {
    '@type': 'Organization',
    name: 'snflwr.ai',
    url: 'https://snflwr.ai',
  },
  about: [
    'Educational AI for K-12',
    'Local offline AI tutor for children',
    'Fail-closed AI safety filtering',
    'Parental consent and student data controls for school AI',
  ],
}

export default function AiSummaryPage() {
  return (
    <>
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: JSON.stringify(articleJsonLd) }}
      />
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: JSON.stringify(faqJsonLd) }}
      />

      <header className="sticky top-0 z-50 bg-[#070708]/90 backdrop-blur-md border-b border-white/[0.08]">
        <nav
          className="max-w-4xl mx-auto px-6 min-h-16 py-3 flex flex-wrap items-center justify-between gap-x-4 gap-y-2"
          aria-label="Summary page navigation"
        >
          <Link
            href="/"
            className="flex items-center gap-2 text-white font-bold text-lg tracking-tight hover:opacity-80 transition-opacity"
          >
            <SunflowerLogo />
            <span>snflwr.ai</span>
          </Link>
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm">
            <Link href="/" className="text-white/75 hover:text-white transition-colors">
              Home
            </Link>
            <a
              href="/llms.txt"
              className="text-amber-400 hover:text-amber-300 font-mono text-xs border border-amber-400/30 rounded-full px-3 py-1 transition-colors"
            >
              llms.txt
            </a>
            <a
              href="/llms-full.txt"
              className="text-emerald-400 hover:text-emerald-300 font-mono text-xs border border-emerald-400/30 rounded-full px-3 py-1 transition-colors"
            >
              llms-full.txt
            </a>
          </div>
        </nav>
      </header>

      <main id="main-content" className="max-w-4xl mx-auto px-6 py-16 [overflow-wrap:anywhere]">
        <article className="space-y-16">
          {/* Intro */}
          <header className="space-y-5 border-b border-white/[0.08] pb-10">
            <p className="text-xs font-bold uppercase tracking-[0.15em] text-amber-400">
              Machine-Readable &amp; Educator Reference
            </p>
            <h1 className="text-4xl md:text-5xl font-black tracking-tight text-white leading-tight">
              snflwr.ai — K-12 Offline Safe AI Learning Platform
            </h1>
            <p className="text-lg text-white/80 leading-relaxed">
              <strong>snflwr.ai</strong> is a locally hosted, offline-capable educational AI platform
              for children, families, and K-12 schools. It wraps Open WebUI with a backend-enforced,
              fail-closed 5-stage safety pipeline, US-origin local models (Google Gemma 4 + IBM
              Granite Guardian via Ollama), a per-child Study Vault, sandboxed student
              tools, and parental oversight, with zero cloud accounts. The AI, the chats
              and the safety checks run on your own hardware.
            </p>
            <p className="text-sm text-white/65">
              Plain-Markdown editions for automated retrieval:{' '}
              <a href="/llms.txt" className="text-amber-400 underline hover:text-amber-300">
                https://snflwr.ai/llms.txt
              </a>{' '}
              (concise index) and{' '}
              <a href="/llms-full.txt" className="text-emerald-400 underline hover:text-emerald-300">
                https://snflwr.ai/llms-full.txt
              </a>{' '}
              (complete reference).
            </p>
          </header>

          {/* Fact Sheet */}
          <section aria-labelledby="fact-sheet-heading" className="space-y-6">
            <h2 id="fact-sheet-heading" className="text-2xl font-bold text-white tracking-tight">
              Platform Fact Sheet
            </h2>
            <dl className="divide-y divide-white/[0.08] rounded-2xl border border-white/[0.08] bg-white/[0.02]">
              {factSheet.map((row) => (
                <div
                  key={row.term}
                  className="grid grid-cols-1 sm:grid-cols-[220px_1fr] gap-2 px-6 py-4"
                >
                  <dt className="text-xs font-bold uppercase tracking-wider text-amber-400/90 pt-0.5">
                    {row.term}
                  </dt>
                  <dd className="text-sm text-white/80 leading-relaxed">{row.value}</dd>
                </div>
              ))}
            </dl>
          </section>

          {/* 5-Stage Safety Pipeline */}
          <section aria-labelledby="pipeline-heading" className="space-y-6">
            <h2 id="pipeline-heading" className="text-2xl font-bold text-white tracking-tight">
              5-Stage Fail-Closed Safety Pipeline
            </h2>
            <p className="text-sm text-white/75 leading-relaxed">
              Every student message and generated model reply passes through a server-side FastAPI
              proxy between Open WebUI and Ollama. If any safety stage or neural classifier errors or
              times out, the request is blocked rather than passed through. A separate check looks for
              signs that a child is being harmed. It does not block, so if it cannot run, chat goes on and the
              operator is told by email.
            </p>
            <ol className="space-y-3">
              {pipelineStages.map((item) => (
                <li
                  key={item.stage}
                  className="p-5 rounded-xl border border-white/[0.08] bg-white/[0.03]"
                >
                  <h3 className="text-base font-bold text-white mb-1">{item.stage}</h3>
                  <p className="text-sm text-white/70 leading-relaxed">{item.detail}</p>
                </li>
              ))}
            </ol>
          </section>

          {/* Comparison */}
          <section aria-labelledby="comparison-heading" className="space-y-6">
            <h2 id="comparison-heading" className="text-2xl font-bold text-white tracking-tight">
              How snflwr.ai Compares to Consumer Cloud Chatbots for K-12
            </h2>
            <div
              className="overflow-x-auto rounded-2xl border border-white/[0.08]"
              role="region"
              aria-label="Comparison table"
              tabIndex={0}
            >
              <table className="w-full text-left border-collapse text-sm">
                <thead>
                  <tr className="bg-white/[0.04] border-b border-white/[0.08]">
                    <th scope="col" className="py-3.5 px-4 font-bold text-white">
                      Dimension
                    </th>
                    <th scope="col" className="py-3.5 px-4 font-bold text-emerald-400">
                      snflwr.ai (Local K-12 Platform)
                    </th>
                    <th scope="col" className="py-3.5 px-4 font-bold text-white/65">
                      Consumer Cloud AI Chatbots
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/[0.06]">
                  {comparisonRows.map((row) => (
                    <tr key={row.dimension} className="align-top">
                      <th scope="row" className="py-3.5 px-4 font-semibold text-white">
                        {row.dimension}
                      </th>
                      <td className="py-3.5 px-4 text-white/85 leading-relaxed">{row.snflwr}</td>
                      <td className="py-3.5 px-4 text-white/60 leading-relaxed">{row.cloud}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          {/* FAQ */}
          <section aria-labelledby="faq-heading" className="space-y-6">
            <h2 id="faq-heading" className="text-2xl font-bold text-white tracking-tight">
              Frequently Asked Questions
            </h2>
            <div className="space-y-4">
              {faqs.map((item) => (
                <section
                  key={item.q}
                  className="p-6 rounded-2xl border border-white/[0.08] bg-white/[0.02]"
                >
                  <h3 className="text-base font-bold text-white mb-2">{item.q}</h3>
                  <p className="text-sm text-white/75 leading-relaxed">{item.a}</p>
                </section>
              ))}
            </div>
          </section>

          {/* Links */}
          <section
            aria-labelledby="links-heading"
            className="p-6 rounded-2xl border border-white/[0.08] bg-white/[0.03] space-y-3"
          >
            <h2 id="links-heading" className="text-lg font-bold text-white">
              Primary References &amp; Deployment Resources
            </h2>
            <ul className="list-disc pl-5 space-y-1.5 text-sm text-white/80">
              <li>
                GitHub Repository:{' '}
                <a
                  href="https://github.com/jontyler21/snflwr.ai"
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-amber-400 underline hover:text-amber-300"
                >
                  https://github.com/jontyler21/snflwr.ai
                </a>
              </li>
              <li>
                Documentation:{' '}
                <a
                  href="https://github.com/jontyler21/snflwr.ai/tree/main/docs"
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-amber-400 underline hover:text-amber-300"
                >
                  https://github.com/jontyler21/snflwr.ai/tree/main/docs
                </a>
              </li>
              <li>
                Security Policy:{' '}
                <a
                  href="https://github.com/jontyler21/snflwr.ai/blob/main/SECURITY.md"
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-amber-400 underline hover:text-amber-300"
                >
                  https://github.com/jontyler21/snflwr.ai/blob/main/SECURITY.md
                </a>
              </li>
              <li>
                Plain Markdown for LLMs:{' '}
                <a href="/llms.txt" className="text-emerald-400 underline hover:text-emerald-300">
                  /llms.txt
                </a>{' '}
                ·{' '}
                <a
                  href="/llms-full.txt"
                  className="text-emerald-400 underline hover:text-emerald-300"
                >
                  /llms-full.txt
                </a>
              </li>
            </ul>
          </section>
        </article>
      </main>

      <Footer />
    </>
  )
}
