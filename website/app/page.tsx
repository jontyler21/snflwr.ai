import FloatingSunflowers from './components/FloatingSunflowers'
import { MotionProvider, PauseMotion } from './components/Motion'
import Nav from './components/Nav'
import Hero from './components/Hero'
import Features from './components/Features'
import HowItWorks from './components/HowItWorks'
import SafetyGuarantees from './components/SafetyGuarantees'
import CTA from './components/CTA'
import Footer from './components/Footer'

export default function Home() {
  return (
    <MotionProvider>
      <FloatingSunflowers />
      <Nav />
      <PauseMotion />
      <main id="main-content">
        <Hero />
        <Features />
        <HowItWorks />
        <SafetyGuarantees />
        <CTA />
      </main>
      <Footer />
    </MotionProvider>
  )
}
