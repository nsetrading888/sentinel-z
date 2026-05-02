// PM2 Ecosystem Config
// Usage: pm2 start ecosystem.config.js
// Auto-restarts if the process crashes (< 5 seconds restart time)

module.exports = {
  apps: [
    {
      name: "sentinel-bot",
      script: "python",
      args: "main.py",
      cwd: "./",
      interpreter: "none",
      watch: false,
      autorestart: true,
      max_restarts: 50,
      restart_delay: 4000,    // 4 seconds — back up in < 5s
      exp_backoff_restart_delay: 100,
      max_memory_restart: "512M",
      env: {
        ENV: "production",
        PYTHONPATH: ".",
        TZ: "Asia/Kolkata",
      },
      error_file: "logs/pm2_bot_error.log",
      out_file: "logs/pm2_bot_out.log",
      log_date_format: "YYYY-MM-DD HH:mm:ss",
    },
    {
      name: "sentinel-gui",
      script: "streamlit",
      args: "run gui/dashboard.py --server.port=8501 --server.address=0.0.0.0 --server.headless=true",
      cwd: "./",
      interpreter: "none",
      watch: false,
      autorestart: true,
      max_restarts: 20,
      env: {
        PYTHONPATH: ".",
        TZ: "Asia/Kolkata",
      },
      error_file: "logs/pm2_gui_error.log",
      out_file: "logs/pm2_gui_out.log",
    },
  ],
};
