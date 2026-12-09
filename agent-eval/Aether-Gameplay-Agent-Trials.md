# Æther gameplay-agent evaluation on MSI

The two public checkpoints were verified against publisher SHA-256 metadata and were loaded with PyTorch restricted deserialization (weights_only=True). No game was launched, no game data was recorded, and neither console was changed. Neither stock live input bridge was started.

## NitroGen: full model inference passed
Official MineDojo source at 32608444660950ffda95e1e57c79632ad65bea10.
Official nvidia/NitroGen ng.pt, 1,974,723,762 bytes, SHA-256 a266f5fb9c7dbdcdf97216558d2d82075a9a994b824cda69afa9fd3280260a81.
RTX 4060 Laptop GPU. Six distinct/repeated synthetic views returned finite action tensors. Each reply contained 18 steps of button predictions and two joystick tensors.
The first pass was 1,681 ms; five subsequent passes had 514 ms median and 540 ms maximum. Peak PyTorch CUDA allocation was 1,912 MiB. This measures image-to-action prediction only, not whether actions were correct or reached a game. The test was direct in-process, offline, without opening the default network server.
Source: https://github.com/MineDojo/NitroGen

## Open Pixel2Play 150M: weights and vision passed, policy runtime not ready
Official source at a329d98cbe62119679a254d71bea6446773541bc. The pinned public checkpoint and its hash are in p2p-150m-manifest.json. Restricted loading opened all 624 state tensors. The exact convolutional vision subnetwork loaded 246 tensors with strict matching and produced finite 1x1024 embeddings on all six images. Repeated frames matched and distinct views changed the output. Median warm vision time was 10.42 ms; it cannot be compared with NitroGen's full policy latency.
The upstream inference CLI was tried on the existing Windows Python 3.11 GPU runtime, then retried with separate folder-local prerequisites. It stops importing the compiled elefant_rust.zmq_queue extension. The upstream project pins Python 3.13.2; its documented live stack uses WSL and Recap. The MSI has Docker's WSL distribution, not the documented Ubuntu runtime. A headless policy port or the supported Linux runtime with its native extension remains to be tested. No WSL configuration was changed. The stock Recap recipe writes gameplay video and input records, so it was not run.
Source: https://github.com/elefant-ai/open-p2p

## SIMA 2: no testable public download found
DeepMind describes access as a limited research preview. No application was submitted.
Source: https://deepmind.google/blog/sima-2-an-agent-that-plays-reasons-and-learns-with-you-in-virtual-3d-worlds/

## Next test
Use a local offline test scene and a receiver that can show what the game actually accepted. Require focus checks and STOP to work before enabling input. Then run a short, observable objective and measure actual delivery latency. Keep the 4B planning model outside the input loop. Do not judge a policy by the overlay or by the vision encoder alone.