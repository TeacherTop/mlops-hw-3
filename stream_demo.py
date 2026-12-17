import os
import sys
import httpx

with httpx.stream("POST", "http://agent:8000/sessions/demo-stream/stream",
                  headers={"Authorization": "Bearer " + os.environ["ALICE_TOKEN"]},
                  json={"text": sys.argv[1]}, timeout=130) as response:
    for line in response.iter_lines():
        print(line, flush=True)
