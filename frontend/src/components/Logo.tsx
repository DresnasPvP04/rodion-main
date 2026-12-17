interface LogoProps {
  className?: string
  /** `light` on a dark ground: the same drawing in the pale greys of the dark-mode favicon. */
  tone?: 'dark' | 'light'
}

/**
 * The logo, as the owner drew it (public/fisclogo6.svg), with no background. Decorative: the
 * name is always written beside or below it.
 */
export function Logo({ className = 'h-5 w-auto', tone = 'dark' }: LogoProps) {
  const file = tone === 'light' ? '/fisclogo6-light.svg' : '/fisclogo6.svg'
  return <img src={file} alt="" className={`shrink-0 ${className}`} />
}
