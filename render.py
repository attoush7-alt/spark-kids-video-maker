
import os
import json
import time
import subprocess
import requests
from pathlib import Path

# ==========================================
# SPARK KIDS - AGNES AI VIDEO RENDERER
# ==========================================

API_KEY = os.environ.get("AGNES_API_KEY", "").strip()

BASE_URL = "https://apihub.agnes-ai.com"
CREATE_URL = f"{BASE_URL}/v1/videos"
STATUS_URL = f"{BASE_URL}/agnesapi"

MODEL = "agnes-video-2.5-flash"

OUTPUT_DIR = Path("output")
OUTPUT_FILE = OUTPUT_DIR / "spark-kids.mp4"

MAX_CREATE_ATTEMPTS = 8
MAX_STATUS_ATTEMPTS = 80

CREATE_WAIT_SECONDS = [
    20, 40, 60, 90, 120, 150, 180
]

HEADERS = {
    "Authorization": f"Bearer {API_KEY}",
    "Content-Type": "application/json",
    "Accept": "application/json"
}

SESSION = requests.Session()


def stop(message):
    raise RuntimeError(message)


# ==========================================
# READ STORY
# ==========================================

def load_story():

    event_path = os.environ.get("GITHUB_EVENT_PATH")

    if not event_path or not Path(event_path).exists():
        stop("GitHub event file was not found.")

    with open(event_path, "r", encoding="utf-8") as file:
        event = json.load(file)

    payload = event.get("client_payload", {})
    story = payload.get("story")

    if not isinstance(story, dict):
        stop("Story was not found in client_payload.story.")

    scenes = story.get("scenes")

    if not isinstance(scenes, list) or len(scenes) != 6:
        stop("Story must contain exactly 6 scenes.")

    print("Story:", story.get("title", "Untitled"))
    print("Scenes found:", len(scenes))

    return scenes


# ==========================================
# RESPONSE HELPERS
# ==========================================

def get_result(data):

    if not isinstance(data, dict):
        return {}

    result = data.get("data")

    if isinstance(result, dict):
        return result

    return data


def get_video_id(data):

    result = get_result(data)

    return (
        result.get("video_id")
        or result.get("videoId")
        or result.get("id")
        or data.get("video_id")
        or data.get("videoId")
        or data.get("id")
    )


# ==========================================
# CREATE VIDEO WITH AUTOMATIC RETRIES
# ==========================================

def create_video(prompt, scene_number):

    payload = {
        "model": MODEL,
        "prompt": prompt,
        "mode": "text",
        "seconds": "8",
        "size": "720P",
        "aspect_ratio": "9:16",
        "n": 1
    }

    for attempt in range(1, MAX_CREATE_ATTEMPTS + 1):

        print(
            f"Scene {scene_number}: "
            f"creation attempt {attempt}/{MAX_CREATE_ATTEMPTS}"
        )

        try:

            response = SESSION.post(
                CREATE_URL,
                headers=HEADERS,
                json=payload,
                timeout=180
            )

        except requests.RequestException as error:

            print("Connection error:", str(error))

            if attempt == MAX_CREATE_ATTEMPTS:
                stop(
                    f"Scene {scene_number}: "
                    "connection retries exhausted."
                )

            wait = CREATE_WAIT_SECONDS[
                min(attempt - 1, len(CREATE_WAIT_SECONDS) - 1)
            ]

            print(f"Retrying after {wait} seconds...")
            time.sleep(wait)
            continue

        if response.ok:

            try:
                data = response.json()
            except ValueError:
                stop("AgnesAI returned invalid JSON.")

            video_id = get_video_id(data)

            if not video_id:
                stop(
                    f"Scene {scene_number}: "
                    f"video ID missing in response: {data}"
                )

            print(f"Scene {scene_number} accepted.")
            print("Video ID:", video_id)

            return video_id

        error_text = response.text[:1500]

        retryable = response.status_code in (
            429, 500, 502, 503, 504
        )

        if not retryable:

            stop(
                f"Scene {scene_number} failed: "
                f"HTTP {response.status_code}: {error_text}"
            )

        print(
            f"Temporary AgnesAI error "
            f"HTTP {response.status_code}: {error_text}"
        )

        if attempt == MAX_CREATE_ATTEMPTS:

            stop(
                f"Scene {scene_number}: "
                "maximum creation retries reached."
            )

        wait = CREATE_WAIT_SECONDS[
            min(attempt - 1, len(CREATE_WAIT_SECONDS) - 1)
        ]

        print(f"Waiting {wait} seconds before retry...")
        time.sleep(wait)

    stop(f"Scene {scene_number}: creation failed.")


# ==========================================
# WAIT FOR VIDEO RESULT
# ==========================================

def get_video_url(video_id, scene_number):

    print(f"Waiting for scene {scene_number} generation...")

    for attempt in range(1, MAX_STATUS_ATTEMPTS + 1):

        try:

            response = SESSION.get(
                STATUS_URL,
                headers=HEADERS,
                params={
                    "video_id": video_id,
                    "model_name": MODEL
                },
                timeout=90
            )

        except requests.RequestException as error:

            print("Status connection error:", str(error))
            time.sleep(15)
            continue

        if response.status_code in (429, 500, 502, 503, 504):

            print(
                f"Temporary status error: "
                f"HTTP {response.status_code}"
            )

            time.sleep(20)
            continue

        if not response.ok:

            stop(
                f"Scene {scene_number} status failed: "
                f"HTTP {response.status_code}: "
                f"{response.text[:1000]}"
            )

        try:
            data = response.json()
        except ValueError:

            print("Invalid status JSON. Retrying...")
            time.sleep(15)
            continue

        result = get_result(data)

        status = str(
            result.get("status", "")
        ).lower()

        video_url = (
            result.get("url")
            or result.get("video_url")
            or result.get("videoUrl")
        )

        print(
            f"Scene {scene_number}: "
            f"status={status or 'unknown'} "
            f"check={attempt}/{MAX_STATUS_ATTEMPTS}"
        )

        if video_url and status in (
            "completed",
            "success",
            "succeeded",
            "finished"
        ):

            return video_url

        if status in (
            "failed",
            "error",
            "cancelled"
        ):

            stop(
                f"Scene {scene_number} generation failed: {data}"
            )

        time.sleep(15)

    stop(
        f"Scene {scene_number}: "
        "generation status timeout."
    )


# ==========================================
# DOWNLOAD VIDEO
# ==========================================

def download_video(url, destination):

    print("Downloading:", destination.name)

    try:

        response = SESSION.get(
            url,
            timeout=240,
            stream=True
        )

        response.raise_for_status()

        with open(destination, "wb") as file:

            for chunk in response.iter_content(
                chunk_size=1024 * 1024
            ):

                if chunk:
                    file.write(chunk)

    except Exception:

        if destination.exists():
            destination.unlink()

        raise

    if (
        not destination.exists()
        or destination.stat().st_size == 0
    ):

        stop(f"Downloaded video is empty: {destination}")

    print(
        f"Download complete: "
        f"{destination.stat().st_size} bytes"
    )


# ==========================================
# RENDER ONE SCENE
# ==========================================

def render_scene(scene, index):

    destination = OUTPUT_DIR / f"scene_{index:02d}.mp4"

    # Reuse a completed scene during this workflow run.
    if destination.exists() and destination.stat().st_size > 0:

        print(f"Scene {index} already downloaded. Skipping.")
        return destination

    prompt = (
        scene.get("visual_prompt_en")
        or scene.get("prompt")
        or scene.get("visual_prompt")
        or scene.get("description")
        or scene.get("text")
    )

    if not prompt:

        stop(
            f"Scene {index} has no visual prompt."
        )

    print("=" * 55)
    print(f"GENERATING SCENE {index}/6")
    print(prompt)
    print("=" * 55)

    video_id = create_video(
        prompt,
        index
    )

    video_url = get_video_url(
        video_id,
        index
    )

    download_video(
        video_url,
        destination
    )

    return destination


# ==========================================
# COMBINE SIX SCENES
# ==========================================

def combine_videos(scene_files):

    list_file = OUTPUT_DIR / "files.txt"

    with open(list_file, "w", encoding="utf-8") as file:

        for path in scene_files:

            safe_path = str(
                path.resolve()
            ).replace("'", "'\\''")

            file.write(
                f"file '{safe_path}'\n"
            )

    command = [
        "ffmpeg",
        "-y",
        "-f", "concat",
        "-safe", "0",
        "-i", str(list_file),
        "-vf",
        "scale=720:1280:force_original_aspect_ratio=increase,"
        "crop=720:1280,fps=24,format=yuv420p",
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", "23",
        "-an",
        "-movflags", "+faststart",
        str(OUTPUT_FILE)
    ]

    print("Combining all scenes...")

    subprocess.run(
        command,
        check=True
    )

    if (
        not OUTPUT_FILE.exists()
        or OUTPUT_FILE.stat().st_size == 0
    ):

        stop("Final video was not created.")

    print("Final video:", OUTPUT_FILE)


# ==========================================
# MAIN
# ==========================================

def main():

    print("=" * 55)
    print("SPARK KIDS RENDERER STARTED")
    print("=" * 55)

    if not API_KEY:

        stop("AGNES_API_KEY GitHub secret is missing.")

    OUTPUT_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    scenes = load_story()

    scene_files = []

    for index, scene in enumerate(scenes, start=1):

        scene_file = render_scene(
            scene,
            index
        )

        scene_files.append(scene_file)

    combine_videos(scene_files)

    print("=" * 55)
    print("SPARK KIDS RENDER COMPLETED SUCCESSFULLY")
    print("=" * 55)


if __name__ == "__main__":
    main()
