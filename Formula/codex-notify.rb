class CodexNotify < Formula
  desc "Play local macOS sounds for Codex approvals and completed turns"
  homepage "https://github.com/KentoYana/homebrew-codex-notify"
  url "https://raw.githubusercontent.com/KentoYana/homebrew-codex-notify/v0.1.0/codex_notify.py"
  sha256 "34a72dc97224118885991acb39ce390ae241542c375b84dc3a2e0d6c16afac85"
  license "MIT"

  depends_on :macos
  depends_on "python@3.13"

  def install
    python = formula_opt_bin("python@3.13")/"python3.13"
    inreplace "codex_notify.py", "#!/usr/bin/env python3", "#!#{python}"
    bin.install "codex_notify.py" => "codex-notify"
  end

  service do
    run [opt_bin/"codex-notify", "watch"]
    keep_alive true
    process_type :background
    log_path var/"log/codex-notify.log"
    error_log_path var/"log/codex-notify.log"
  end

  test do
    assert_match "codex-notify 0.1.0", shell_output("#{bin}/codex-notify --version")
  end
end
