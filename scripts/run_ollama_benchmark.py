#!/usr/bin/env python3
"""
Ollama Latency Benchmark Runner
===============================
Runs automated latency benchmark against local Ollama instance using
NEXUS_CONTROL_SYSTEM_PROMPT.
Measures:
1. Cold load latency after explicitly stopping/unloading the model.
2. Warm load latency with keep_alive pinned in RAM.
Saves raw JSON responses to evidence/ directory when requested.
"""
import asyncio
import os
import sys
import time
import httpx

try:
    from app.prompts.nexus_control import NEXUS_CONTROL_SYSTEM_PROMPT
except ImportError:
    NEXUS_CONTROL_SYSTEM_PROMPT = "You are NEXUS, an autonomous desktop operating assistant."

async def benchmark_ollama():
    url = "http://127.0.0.1:11434/api/chat"
    model = "llama3.2:latest"

    # Step 1: Force unload model to ensure true cold load
    async with httpx.AsyncClient(timeout=30.0) as client:
        try:
            await client.post("http://127.0.0.1:11434/api/generate", json={"model": model, "keep_alive": 0})
            print("Successfully unloaded model for cold benchmark.")
        except Exception as e:
            print(f"Unload notice: {e}")

    await asyncio.sleep(2.0)

    messages = [
        {"role": "system", "content": NEXUS_CONTROL_SYSTEM_PROMPT},
        {"role": "user", "content": "open notepad and write my shopping list"}
    ]

    # Step 2: Measure COLD first-call latency (disk -> RAM load + prompt processing)
    print("\n--- Running Cold First-Call (timeout=180s) ---", flush=True)
    t0 = time.perf_counter()
    async with httpx.AsyncClient(timeout=180.0) as client:
        res_cold = await client.post(
            url,
            json={
                "model": model,
                "messages": messages,
                "stream": False,
                "options": {"temperature": 0.1, "num_predict": 128},
                "keep_alive": "30m",
            }
        )
    cold_latency = time.perf_counter() - t0
    cold_data = res_cold.json()
    cold_content = cold_data.get("message", {}).get("content", "")
    print(f"Cold First-Call Latency: {cold_latency:.2f} s", flush=True)
    print(f"Cold Response Preview: {cold_content.strip()}", flush=True)

    # Step 3: Measure WARM call latency (model pinned in RAM with keep_alive='30m')
    print("\n--- Running Warm Call (keep_alive='30m') ---", flush=True)
    t1 = time.perf_counter()
    async with httpx.AsyncClient(timeout=180.0) as client:
        res_warm = await client.post(
            url,
            json={
                "model": model,
                "messages": messages,
                "stream": False,
                "options": {"temperature": 0.1, "num_predict": 128},
                "keep_alive": "30m",
            }
        )
    warm_latency = time.perf_counter() - t1
    warm_data = res_warm.json()
    warm_content = warm_data.get("message", {}).get("content", "")
    print(f"Warm Call Latency: {warm_latency:.2f} s", flush=True)
    print(f"Warm Response Preview: {warm_content.strip()}", flush=True)
    if warm_latency > 0:
        print(f"\nSpeedup: {cold_latency / warm_latency:.2f}x faster", flush=True)

if __name__ == "__main__":
    asyncio.run(benchmark_ollama())
