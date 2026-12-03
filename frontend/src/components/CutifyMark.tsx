/** The Cutify "C" mark, traced from the logo. The ink follows the text colour, so it
 * reads on the dark and the light theme; the cut keeps the brand purple. */
export function CutifyMark({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 64 64" className={className} aria-hidden="true">
      <path
        fill="currentColor"
        d="M49.4 38.1L42.0 45.3L32.1 45.3L32.1 45.7L42.9 58.0L43.8 58.0L46.8 56.9L51.1 54.5L53.7 52.6L56.5 49.8L58.4 47.2L58.4 47.0ZM22.4 28.9L10.1 42.2L10.3 43.3L11.8 46.1L14.2 49.4L17.9 53.0L21.3 55.6L24.8 57.6L25.2 57.6L26.7 58.4L32.3 60.1L33.2 60.1L34.5 60.6L35.8 60.6L36.0 60.8L37.5 60.8L37.7 61.0L41.8 61.0L41.2 59.9L38.4 56.9L35.8 53.7L22.4 38.6L22.4 31.9L22.6 31.7L22.6 29.1ZM43.1 6.0L34.5 15.5L31.9 18.7L42.0 18.7L49.4 25.9L56.7 18.7L58.4 16.8L56.7 14.4L52.4 10.3L49.8 8.6L46.3 6.9L44.0 6.0ZM42.0 3.0L37.7 3.0L37.5 3.2L35.8 3.2L35.6 3.4L33.2 3.6L33.0 3.9L30.6 4.3L26.3 5.8L22.8 7.5L19.8 9.5L17.7 11.2L13.3 15.5L11.2 18.3L9.3 21.5L7.7 24.8L6.7 27.8L6.2 30.4L6.0 30.6L6.0 31.7L5.8 31.9L5.8 33.4L5.6 33.6L5.6 40.1L5.8 40.3L5.8 41.6L6.2 42.7L26.5 20.7Z"
      />
      <path
        fill="#7C3AED"
        d="M22.4 28.9L10.1 42.2L10.3 43.3L11.2 45.0L13.6 48.5L23.3 39.7L22.4 38.6L22.4 31.9L22.6 31.7L22.6 29.1Z"
      />
    </svg>
  )
}
