import type { Metadata } from 'next'
import Link from 'next/link'
import protocol from '../../content/crisis-protocol.json'
import Footer from '../components/Footer'
import SunflowerLogo from '../components/SunflowerLogo'

// The app shows the same text at /dashboard/crisis-protocol from its own copy of the
// file. tests/test_crisis_protocol_page.py keeps the two identical.

type Section = { heading: string; paragraphs?: string[]; items?: string[] }

const sections: Section[] = protocol.sections

export const metadata: Metadata = {
  title: `${protocol.title} — snflwr.ai`,
  description:
    'What the snflwr.ai tutor does when a child writes about suicide, self-harm, an eating disorder or being hurt by someone: how it is recognized, what the child sees, and who is told.',
  alternates: {
    canonical: '/crisis-protocol/',
  },
}

export default function CrisisProtocolPage() {
  return (
    <>
      <header className="sticky top-0 z-50 bg-[#070708]/90 backdrop-blur-md border-b border-white/[0.08]">
        <nav
          className="max-w-3xl mx-auto px-6 h-16 flex items-center justify-between"
          aria-label="Crisis protocol page navigation"
        >
          <Link
            href="/"
            className="flex items-center gap-2 text-white font-bold text-lg tracking-tight hover:opacity-80 transition-opacity"
          >
            <SunflowerLogo />
            <span>snflwr.ai</span>
          </Link>
          <Link href="/" className="text-sm text-white/75 hover:text-white transition-colors">
            Home
          </Link>
        </nav>
      </header>

      <main id="main-content" className="max-w-3xl mx-auto px-6 py-16">
        <h1 className="text-3xl md:text-4xl font-black tracking-tight text-white leading-tight mb-5">
          {protocol.title}
        </h1>
        <p className="text-lg text-white/80 leading-relaxed">{protocol.intro}</p>

        {sections.map((section) => (
          <section key={section.heading} className="mt-12 space-y-4">
            <h2 className="text-2xl font-bold text-white tracking-tight">{section.heading}</h2>
            {section.paragraphs?.map((text) => (
              <p key={text} className="text-base text-white/80 leading-relaxed">
                {text}
              </p>
            ))}
            {section.items && (
              <ul className="list-disc pl-6 space-y-2 text-base text-white/80 leading-relaxed">
                {section.items.map((text) => (
                  <li key={text}>{text}</li>
                ))}
              </ul>
            )}
          </section>
        ))}

        <p className="mt-12 text-sm text-white/60">Last changed {protocol.updated}.</p>
      </main>
      <Footer />
    </>
  )
}
