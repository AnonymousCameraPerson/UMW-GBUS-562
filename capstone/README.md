## What It Does
This tool is for the company I work at, where I work on modeling and simulation projects. In my project, we have an simulation environment that can run predefined scenarios. We have an Agentic Scenario Service that allows a user to command a certain entity to be spawned in to the environment and attack an entity in the scenario. The problem that this capstone addresses is knowing the available entities for spawning in and the validating the user's instructions. The tool takes the user's input and checks its documents to verify if the requested entity, or entities, exist. It also searches documents for definitions of what the user requested, such as which entities are in a 'fleet'. The agent plans to spawn and asks for a user's permission. Upon creation of the plan, the entities spawned are removed from the list of available entities. A user can reject the plan and the entities will be added back to the list.

## Demo
[Watch the demo video (screen recording of the web app)](demo.mov)
![Scenario Planner web app](screenshot.png)

## How to Run
Requires macOS and Python 3.13. Before running, put your Anthropic API key in a file named API-Key.rtf in the folder above UMW-GBUS-562.

```
git clone https://github.com/AnonymousCameraPerson/UMW-GBUS-562.git
cd UMW-GBUS-562
python3.13 -m venv .venv
.venv/bin/pip install -r capstone/requirements.txt
.venv/bin/python capstone/web_app.py    # then open http://127.0.0.1:8000 in a browser
```
