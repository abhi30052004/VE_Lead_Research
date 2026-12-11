export function LoginWelcome() {
  return (
    <div
      role="status"
      aria-live="polite"
      aria-label="Login successful"
      data-testid="ve-post-login-loader"
      className="fixed inset-0 z-50 grid place-items-center bg-slate-950/45 px-6 backdrop-blur-md"
    >
      <div className="flex flex-col items-center gap-4 text-center">
        <svg
          viewBox="0 0 128 128"
          className="ve-welcome-logo h-20 w-20 drop-shadow-lg sm:h-24 sm:w-24"
          aria-hidden="true"
        >
          <path
            d="M 28 12 C 50 10, 76 10, 96 12 C 110 14, 114 22, 115 36 C 117 56, 117 76, 114 96 C 112 108, 104 114, 90 116 C 70 118, 48 118, 30 115 C 16 113, 12 104, 11 90 C 9 68, 9 46, 12 28 C 14 17, 19 13, 28 12 Z"
            fill="#00E5B4"
          />
          <circle cx="58" cy="50" r="14.5" fill="none" stroke="#06090F" strokeWidth="10" />
          <path
            d="M 27 45 Q 43 75 56 88 Q 58 90 61 87 L 104 20"
            fill="none"
            stroke="#06090F"
            strokeWidth="10.5"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
        <div className="ve-welcome-name space-y-1">
          <p className="text-2xl font-extrabold tracking-tight text-white sm:text-3xl">Virtual Employee</p>
          <p className="text-sm font-medium text-white">Login successful</p>
        </div>
      </div>
    </div>
  );
}
