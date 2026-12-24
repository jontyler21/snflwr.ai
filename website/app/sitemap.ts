import type { MetadataRoute } from 'next'
import protocol from '../content/crisis-protocol.json'

export const dynamic = 'force-static'

export default function sitemap(): MetadataRoute.Sitemap {
  return [
    {
      url: 'https://snflwr.ai/',
      lastModified: new Date('2026-12-20'),
      changeFrequency: 'weekly',
      priority: 1,
    },
    {
      url: 'https://snflwr.ai/ai-summary/',
      lastModified: new Date('2026-12-20'),
      changeFrequency: 'weekly',
      priority: 0.9,
    },
    {
      url: 'https://snflwr.ai/crisis-protocol/',
      lastModified: new Date(protocol.updated),
      changeFrequency: 'monthly',
      priority: 0.7,
    },
  ]
}
