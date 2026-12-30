const steps = [
  {
    num: '1',
    title: 'Student opens chat, Study Vault, or sandboxed tools',
    desc: 'Students learn inside an Open WebUI workspace backed by a private SilverBullet Study Vault, browser-only Pyodide Python sandbox, whiteboard, and offline science simulations. A parent or teacher sets up each child’s profile and chat account.',
    extra: null,
  },
  {
    num: '2',
    title: 'Message passes through 5-stage safety pipeline',
    desc: 'Every message is inspected before inference: input validation → Unicode normalization → pattern & disclosure matching → neural safety classification → age-adaptive rules. Any error fails closed.',
    extra: [
      'Input validation',
      'Unicode normalization',
      'Pattern & disclosure checks',
      'Neural safety classifier',
      'Age-adaptive rules',
    ],
  },
  {
    num: '3',
    title: 'Local US-origin AI processes via Ollama',
    desc: 'Approved prompts run locally on Ollama using Gemma 4 alongside IBM Granite Guardian. Prompts and replies are not sent to a cloud AI service, and GPU acceleration is auto-detected at setup.',
    extra: null,
  },
  {
    num: '4',
    title: 'Checked reply returned, and an adult alerted if needed',
    desc: 'The AI response also passes through the safety pipeline before the student sees it. Most safety alerts reach parents on the dashboard and, once email is set up, by email. Parents can also read their child’s saved chats there.',
    extra: null,
  },
]

export default function HowItWorks() {
  return (
    <section
      id="how-it-works"
      className="relative py-32 overflow-hidden scroll-mt-16"
      aria-labelledby="how-heading"
    >
      {/* Subtle right-side glow */}
      <div
        className="absolute top-1/3 right-0 w-[500px] h-[500px] opacity-[0.05] pointer-events-none"
        style={{
          background: 'radial-gradient(circle, #10b981 0%, transparent 70%)',
          filter: 'blur(80px)',
        }}
        aria-hidden="true"
      />

      <div className="relative z-10 max-w-5xl mx-auto px-6 sm:px-8 lg:px-12">
        {/* Section header */}
        <div className="text-center mb-16 max-w-2xl mx-auto">
          <p className="text-xs font-bold uppercase tracking-[0.15em] text-emerald-500 mb-4">
            Under the hood
          </p>
          <h2
            id="how-heading"
            className="text-4xl md:text-5xl font-black tracking-tight text-white mb-5"
          >
            How It Works
          </h2>
          <p className="text-white/65 leading-relaxed">
            The safety pipeline sits between the student and the model,
            on the server, where the browser cannot switch it off.
          </p>
        </div>

        {/* Steps */}
        <ol
          className="relative max-w-2xl mx-auto"
          aria-label="How snflwr.ai works"
        >
          {steps.map((step, i) => (
            <li
              key={step.num}
              className={[
                'relative flex gap-6',
                i < steps.length - 1 ? 'pb-12' : '',
              ].join(' ')}
            >
              {/* Vertical line connector */}
              {i < steps.length - 1 && (
                <div
                  className="absolute left-5 top-10 bottom-0 w-px origin-top"
                  style={{
                    background:
                      'linear-gradient(to bottom, rgba(251,191,36,0.5), rgba(16,185,129,0.3), transparent)',
                  }}
                  aria-hidden="true"
                />
              )}

              {/* Step number bubble */}
              <div
                className="relative z-10 flex-shrink-0 w-10 h-10 rounded-full bg-amber-500 text-black font-extrabold text-sm flex items-center justify-center shadow-[0_0_0_4px_rgba(251,191,36,0.12)]"
                aria-hidden="true"
              >
                {step.num}
              </div>

              {/* Content */}
              <div className="pt-1.5 flex-1">
                <h3 className="text-base font-bold text-white mb-2 tracking-tight">
                  {step.title}
                </h3>
                <p className="text-sm text-white/65 leading-relaxed mb-3">
                  {step.desc}
                </p>

                {step.extra && (
                  <ul
                    className="flex flex-wrap gap-2"
                    role="list"
                    aria-label="Pipeline stages"
                  >
                    {step.extra.map((stage, si) => (
                      <li
                        key={stage}
                        className="flex items-center gap-1.5 px-3 py-1 rounded-full border border-white/[0.1] bg-white/[0.04] text-xs text-white/75 font-medium"
                      >
                        <span className="text-amber-400 font-bold text-xs" aria-hidden="true">
                          {si + 1}
                        </span>
                        {stage}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </li>
          ))}
        </ol>
      </div>
    </section>
  )
}
