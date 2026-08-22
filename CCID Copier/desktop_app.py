import threading
import time
import webview

# Import your existing Flask app (unchanged)
from main import app


def start_server():
    # Run Flask server
    app.run(port=5000, debug=False, use_reloader=False)


if __name__ == '__main__':
    # Start Flask in background thread
    threading.Thread(target=start_server, daemon=True).start()

    # Small delay to ensure server starts before window opens
    time.sleep(1)

    # Create native desktop window
    webview.create_window(
        "CCID Fetcher",
        "http://localhost:5000",
        width=1200,
        height=800,
        resizable=True
    )

    # Start GUI loop
    webview.start()