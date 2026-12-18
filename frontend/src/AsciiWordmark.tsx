export default function AsciiWordmark({
  className = "ascii-wordmark",
}: {
  className?: string;
}) {
  return (
    <pre
      className={className}
      aria-hidden="true"
    >{String.raw`    /\      ____    _____    _   _    _____        ____    _   _      /\      ____     ____
   /  \    / ___|  | ____|  | \ | |  |_   _|      / ___|  | | | |    /  \    |  _ \   |  _ \
  / /\ \  | |  _   |  _|    |  \| |    | |       | |  _   | | | |   / /\ \   | |_) |  | | | |
 / ____ \ | |_| |  | |___   | |\  |    | |       | |_| |  | |_| |  / ____ \  |  _ <   | |_| |
/_/    \_\ \____|  |_____|  |_| \_|    |_|        \____|   \___/  /_/    \_\ |_| \_\  |____/`}</pre>
  );
}
