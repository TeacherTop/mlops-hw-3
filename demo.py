import os
import sys

import httpx

for question in sys.argv[1:]:
    response = httpx.post("http://agent:8000/sessions/demo/chat",
                          headers={"Authorization": "Bearer " + os.environ["ALICE_TOKEN"]},
                          json={"text": question}, timeout=300)
    print(question, response.text, flush=True)
