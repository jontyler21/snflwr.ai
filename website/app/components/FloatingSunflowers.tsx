'use client'

import { motion } from 'framer-motion'
import { useStill } from './Motion'
import SunflowerLogo from './SunflowerLogo'

const flowers = [
  { x: '8%', y: '12%', size: 52, opacity: 0.16, dur: 22, dx: [-20, 30, -15, 0], dy: [-24, 20, -16, 0] },
  { x: '85%', y: '25%', size: 42, opacity: 0.14, dur: 26, dx: [0, -28, 18, 0], dy: [18, -22, 14, 0] },
  { x: '15%', y: '58%', size: 46, opacity: 0.15, dur: 18, dx: [-18, 25, -10, 0], dy: [-20, 16, -12, 0] },
  { x: '78%', y: '72%', size: 38, opacity: 0.14, dur: 24, dx: [0, -24, 20, 0], dy: [16, -18, 22, 0] },
]

export default function FloatingSunflowers() {
  const still = useStill()

  return (
    <div className="fixed inset-0 pointer-events-none z-0" aria-hidden="true">
      {flowers.map((f, i) => (
        <motion.div
          key={i}
          className="absolute select-none"
          style={{ left: f.x, top: f.y, opacity: f.opacity }}
          animate={
            still
              ? { x: 0, y: 0, rotate: 0 }
              : {
                  x: f.dx,
                  y: f.dy,
                  rotate: [0, 8, -6, 0],
                }
          }
          transition={
            still
              ? { duration: 0 }
              : {
                  duration: f.dur,
                  repeat: Infinity,
                  ease: 'easeInOut',
                }
          }
        >
          <SunflowerLogo size={f.size} />
        </motion.div>
      ))}
    </div>
  )
}
