
import os
import json
import time
import subprocess
import requests
from pathlib import Path

# =====================================
# SPARK KIDS - VIDEO RENDERER
# =====================================

API_KEY = os.environ.get("AGNES_API_KEY", "").strip()

BASE_URL = "https://apihub.agnes-ai.com"
CREATE_URL = f"{BASE_URL}/v1/videos"
STATUS_URL = f"{BASE_URL}/agnesapi"

MODEL = "agnes-video-2.5-flash"

OUTPUT_DIR = Path("output")
OUTPUT_FILE = OUTPUT_DIR / "spark-kids.mp4"

HEADERS = {
    "Authorization": f"Bearer {API_KEY}",
    "Content-Type": "application/json",
    "Accept": "application/json"
}


def stop(message):
    raise RuntimeError(message)


# =====================================
# READ STORY FROM GITHUB EVENT
# =====================================

def load_story():

    event_path = os.environ.get("GITHUB_EVENT_PATH")

    if not event_path or not Path(event_path).exists():
        stop("GitHub event file was not found.")

    with open(event_path, "r", encoding="utf-8") as file:
        event = json.load(file)

    story = event.get("client_payload", {}).get("story")

    if not isinstance(story, dict):
        stop("Story was not found in client_payload.story.")

    scenes = story.get("scenes")

    if not isinstance(scenes, list) or len(scenes) != 6:
        stop("The story must contain exactly 6 scenes.")

    print("Story:", story.get("title", "Untitled"))
    print("Scenes found:", len(scenes))

    return scenes


# =====================================
# SEND SCENE TO AGNES AI
# =====================================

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

    print(f"Sending scene {scene_number} to AgnesAI...")

    response = requests.post(
        CREATE_URL,
        headers=HEADERS,
        json=payload,
        timeout=120
    )

    if not response.ok:
        stop(
            f"Scene {scene_number} creation failed: "
            f"HTTP {response.status_code}: {response.text[:1500]}"
        )

    try:
        data = response.json()
    except ValueError:
        stop(f"AgnesAI returned invalid JSON for scene {scene_number}.")

    print(f"Scene {scene_number} creation response:", data)

    result = data.get("data", data)

    if not isinstance(result, dict):
        stop(f"Unexpected response for scene {scene_number}: {data}")

    video_id = (
        result.get("video_id")
        or result.get("id")
        or data.get("video_id")
        or data.get("id")
    )

    if not video_id:
        stop(f"AgnesAI did not return a video ID for scene {scene_number}.")

    return video_id


# =====================================
# WAIT FOR VIDEO GENERATION
# =====================================

def get_video_url(video_id, scene_number):

    print(f"Waiting for scene {scene_number}...")

    for attempt in range(60):

        response = requests.get(
            STATUS_URL,
            headers=HEADERS,
            params={
                "video_id": video_id,
                "model_name": MODEL
            },
            timeout=60
        )

        if not response.ok:
            print(
                f"Status request failed for scene {scene_number}: "
                f"{response.status_code}"
            )
            time.sleep(15)
            continue

        try:
            data = response.json()
        except ValueError:
            print("Invalid status response.")
            time.sleep(15)
            continue

        print(f"Scene {scene_number} status response:", data)

        result = data.get("data", data)

        if not isinstance(result, dict):
            time.sleep(15)
            continue

        status = str(result.get("status", "")).lower()

        video_url = (
            result.get("url")
            or result.get("video_url")
            or result.get("videoUrl")
        )

        if video_url and status in (
            "completed",
            "success",
            "succeeded",
            "finished"
        ):
            return video_url

        if status in ("failed", "error", "cancelled"):
            stop(
                f"Scene {scene_number} generation failed: {data}"
            )

        time.sleep(15)

    stop(f"Scene {scene_number} timed out.")


# =====================================
# DOWNLOAD VIDEO
# =====================================

def download_video(url, destination):

    response = requests.get(
        url,
        timeout=180
    )

    response.raise_for_status()

    with open(destination, "wb") as file:
        file.write(response.content)

    if not destination.exists() or destination.stat().st_size == 0:
        stop(f"Downloaded video is empty: {destination}")

    print(f"Downloaded: {destination}")


# =====================================
# RENDER ONE SCENE
# =====================================

def render_scene(scene, index):

    prompt = (
        scene.get("visual_prompt_en")
        or scene.get("prompt")
        or scene.get("visual_prompt")
        or scene.get("description")
        or scene.get("text")
    )

    if not prompt:
        stop(f"Scene {index} has no prompt or description.")

    print("=" * 50)
    print(f"GENERATING SCENE {index}/6")
    print(prompt)
    print("=" * 50)

    video_id = create_video(prompt, index)

    video_url = get_video_url(
        video_id,
        index
    )

    destination = OUTPUT_DIR / f"scene_{index:02d}.mp4"

    download_video(
        video_url,
        destination
    )

    return destination


# =====================================
# COMBINE SIX SCENES
# =====================================

def combine_videos(scene_files):

    list_file = OUTPUT_DIR / "files.txt"

    with open(list_file, "w", encoding="utf-8") as file:

        for path in scene_files:

            safe_path = str(path.resolve()).replace("'", "'\\''")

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

    if not OUTPUT_FILE.exists() or OUTPUT_FILE.stat().st_size == 0:
        stop("Final video was not created.")

    print("FINAL VIDEO CREATED:", OUTPUT_FILE)


# =====================================
# MAIN
# =====================================

def main():

    print("STARTING SPARK KIDS RENDERER")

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

    print("=" * 50)
    print("SPARK KIDS RENDER COMPLETED SUCCESSFULLY")
    print("=" * 50)


if __name__ == "__main__":
    main()
