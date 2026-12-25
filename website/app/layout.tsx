import type { Metadata } from 'next'
import { Inter } from 'next/font/google'
import './globals.css'

const inter = Inter({
  subsets: ['latin'],
  display: 'swap',
  variable: '--font-inter',
})

export const metadata: Metadata = {
  title: 'snflwr.ai — K-12 Safe AI Learning Platform',
  description:
    'Your child talks to AI. Every reply is checked first. snflwr.ai wraps Open WebUI with a fail-closed 5-stage safety pipeline, a per-child Study Vault, sandboxed student tools, and parental oversight, running on your own hardware.',
  keywords: [
    'K-12 AI',
    'safe AI for kids',
    'educational AI',
    'parental controls AI',
    'offline AI',
    'child safe AI',
    'student data privacy',
    'snflwr.ai',
  ],
  authors: [{ name: 'snflwr.ai' }],
  alternates: {
    canonical: '/',
  },
  openGraph: {
    title: 'snflwr.ai — Safe AI for K-12',
    description:
      'Your child talks to AI. Every reply is checked first. Local Gemma 4 + IBM Granite Guardian safety pipeline, per-child Study Vault, and sandboxed student tools — zero cloud accounts.',
    url: 'https://snflwr.ai',
    siteName: 'snflwr.ai',
    images: [
      {
        url: '/og-image.png',
        width: 1200,
        height: 630,
        alt: 'snflwr.ai — K-12 Safe AI Learning Platform',
      },
    ],
    locale: 'en_US',
    type: 'website',
  },
  twitter: {
    card: 'summary_large_image',
    title: 'snflwr.ai — Safe AI for K-12',
    description: 'Your child talks to AI. Every reply is checked first.',
    images: ['/og-image.png'],
  },
  icons: { icon: '/favicon.svg' },
  robots: {
    index: true,
    follow: true,
  },
  metadataBase: new URL('https://snflwr.ai'),
}

export default function RootLayout({
  children,
}: {
  children: React.ReactNode
}) {
  return (
    <html lang="en" className={inter.variable}>
      <head>
        <link
          rel="alternate"
          type="text/markdown"
          title="snflwr.ai LLM Index"
          href="https://snflwr.ai/llms.txt"
        />
        <link
          rel="alternate"
          type="text/markdown"
          title="snflwr.ai Full LLM Reference"
          href="https://snflwr.ai/llms-full.txt"
        />
        <script
          type="application/ld+json"
          dangerouslySetInnerHTML={{
            __html: JSON.stringify({
              '@context': 'https://schema.org',
              '@type': 'Organization',
              name: 'snflwr.ai',
              url: 'https://snflwr.ai',
              description: 'K-12 Safe AI Learning Platform',
              logo: 'https://snflwr.ai/favicon.svg',
            }),
          }}
        />
        <script
          type="application/ld+json"
          dangerouslySetInnerHTML={{
            __html: JSON.stringify({
              '@context': 'https://schema.org',
              '@type': 'SoftwareApplication',
              name: 'snflwr.ai',
              url: 'https://snflwr.ai',
              description:
                'K-12 Safe AI Learning Platform — wraps Open WebUI with a fail-closed 5-stage safety pipeline, US-origin local models, a per-child Study Vault, sandboxed student tools, and parental oversight.',
              applicationCategory: 'EducationalApplication',
              license: 'https://github.com/jontyler21/snflwr.ai/blob/main/LICENSE',
              operatingSystem: 'macOS, Windows, Linux',
            }),
          }}
        />
      </head>
      <body className={`${inter.className} antialiased`}>{children}</body>
    </html>
  )
}
