ENGINEERING AI SYSTEMS · FALL 2026 · PROJECT 2

# A claims assistant for late trains

[← Course page](https://www.composablesystems.org/courses/engineering-ai-systems/fa2026/)

![](Project%202_%20A%20claims%20assistant%20for%20late%20trains%20%C2%B7%20Engineering%20AI%20Systems,%20Fall%202026_files/eas-logo_DOLz.png)

> **Updates**
>
> - **Mon 2 Nov, 20:48:** You can now upload on Gradescope. Upload to "Project 2 quick score" for a quick score, and to "Project 2 checkpoint" by Fri 6 Nov, 23:59 to hand in your code.
> - **Mon 2 Nov, 13:53:** You can now chat with your assistant in the course app, in the new Chat tab on the Project 2 page, and everyone in your team can read your chats in the Past chats tab. Your assistant still runs on your computer, and you pay for its model calls from your team's budget. The steps are in the section [Chat with your assistant in the course app](#chat-in-the-course-app). You can still use `chat.py` as before.
> - **Fri 30 Oct, 19:20:** New starter code version 2026-10-30.1 available on the Project 2 page. If you downloaded the starter code earlier on Fri 30 Oct, you have the earlier version. You can tell by the folder you unzipped. The earlier version's folder is called `eais-p2-kit`, and the new version's folder is called `p2-starter`. In the new version, we renamed the package `p2kit` to `p2`. To update, unzip the new version into a new, empty folder and copy your `team/` folder into it. If your code imports `p2kit`, write `p2` instead, e.g., `from p2.errors import BudgetExceeded`.

**Contents**

- [What you build](#what-you-build)
- [Start here](#start-here)
- [What your assistant does](#what-your-assistant-does)
- [An example request](#a-worked-example)
- [What you get](#what-you-get)
- [Chat with your assistant on your computer](#chat-with-your-assistant)
- [Chat with your assistant in the course app](#chat-in-the-course-app)
- [Model calls and costs](#model-calls-and-costs)
- [Rules for your code](#rules-for-your-code)
- [AI tools](#ai-tools)
- [How we score](#how-we-score)
- [Hand in](#hand-in)
- [How we test your assistant](#how-we-test-your-assistant)
- [Teams](#teams)
- [Grading](#grading)
- [Dates](#dates)

In Project 2, your team of three builds a claims assistant for delayed trains, i.e., a chatbot that files compensation claims for train travelers. A traveler writes to the assistant that a train in Switzerland, Germany, France or Italy was late, and the assistant works out what the railway owes and files the claim on the railway's form. We grade your assistant on travelers' requests that you haven't seen.

The starter code has the railways' rule documents but no way to search them, so you build that search yourself.

In the final, we add the rule documents and claim forms of railways that aren't in the starter code, and more than half of the final's points are on those railways. So your assistant has to work with rule documents that you have never seen.

The checkpoint is due on Friday 6 November and the final on Thursday 12 November, both at 23:59.

<a id="what-you-build"></a>
## What you build

You build four parts of the assistant, and you put them in `team/system.py` or in your own modules in the `team/` folder.

1. A search over the rule documents. You build it in `setup` and save it in the cache folder, so that `solve` can read it for each request. The course app has no embedding model, i.e., a model that turns text into numbers so that you can search by meaning.
2. Tool definitions. They describe each tool in the starter code and your own search to the model, so that the model can ask for them.
3. An agent loop in `run_agent`, which `solve` calls. It sends the messages to the model and runs each tool call that the model asks for. Then it adds the results to the messages and calls the model again.
4. A stopping rule. Your loop has to end before the assistant runs out of tool calls or model calls, and the assistant files the claims before the loop ends.

The starter code has tools for the railways' timetables, the claim forms and the rule documents, and a tool for asking the traveler questions. The starter code has no tool definitions, no agent loop and no search over the rule documents.

<a id="start-here"></a>
## Start here

<a id="form-your-team"></a>
### Form your team

1. On the Project 2 page of the course app, pick two classmates. You're a team once both of them confirm, and there is no deadline for teams.
2. On the same page, make your Project 2 token and download the starter code. Your token is a password that your code sends with each model call.

<a id="set-up-the-starter-code"></a>
### Set up the starter code

3. Unzip the starter code, and run every command below in its folder, `p2-starter`.
   - On Windows, use WSL, which runs Linux inside Windows, and run the commands in the WSL terminal.
   - If we send you a new version of the starter code later, unzip it into a new, empty folder and copy your `team/` folder into it.
4. Make a Python 3.10 venv and turn it on. A venv is a folder with its own Python and its own packages, and we grade your code with Python 3.10.

   ```
   uv venv --seed --python 3.10 venv
   source venv/bin/activate
   ```

   If you don't have uv, install it with `curl -LsSf https://astral.sh/uv/install.sh | sh`. In each new terminal, turn the venv on again with `source venv/bin/activate`.
5. Install the packages at the versions we grade with.

   ```
   python3 -m pip install --no-deps -r packages.txt -r requirements.txt
   ```
6. Build the train database, the file `data/trains.sqlite`, which your assistant searches with the three train tools. It has every train and stop of the practice days, and you build it once, in about 25 seconds. The file is about 0.7 GB.

   ```
   python3 -I make_store.py
   ```
7. Copy these two lines from the Project 2 page into your terminal, with your own token.

   ```
   export P2_BASE_URL="https://eais-discussion-production.up.railway.app/api/p2"
   export P2_TOKEN="<your token from the Project 2 page>"
   ```

<a id="run-the-example-and-start-building"></a>
### Run the example and start building

8. Run the example system on the 36 practice requests. The example calls each tool once, except `file_claim`, and it makes no model calls, so you see what each tool returns and the run costs nothing.

   ```
   python3 -I run_practice.py --system examples/example_system.py
   ```
9. Build your assistant in `team/system.py`. The starter code already has this file, with an empty function for each part that you build.

We write `python3 -I` in every command that runs the starter code. With `-I`, Python ignores your own Python settings and the packages outside the venv, so you import the same packages as in grading.

<a id="what-your-assistant-does"></a>
## What your assistant does

Your assistant is the function `solve(request_text, tools)` in `team/system.py`, and we call it once for each traveler's message. To earn the points for a request, your assistant does these four things, in the order that the request calls for.

- It asks the traveler about each fact that the claim depends on and that's missing from the message, one topic at a time, with `tools.ask_traveler(topic)`.
- It looks up the trains and their delays with the three train tools.
- It finds the rule in the railway's rule documents that sets the amount, or that rules out a claim.
- It files one claim per ticket on the railway's claim form with `tools.file_claim(company, fields)`. When nothing is owed, it calls `tools.no_claim(company)` instead.

The 45 rule documents are in German, French, Italian and English. Models count text in tokens, which are pieces of words, and the documents have about 660,000 tokens together, so they don't fit into one model prompt.

<a id="a-worked-example"></a>
## An example request

On Thursday 22 October 2026, Claire writes in French, in practice request P016.

> Hier, j'ai voyagé de Paris Gare de Lyon à Genève Cornavin avec le Lyria de 6h16. Le train est arrivé à Genève Cornavin avec environ 100 minutes de retard. Merci de faire la réclamation pour moi.

For this request, we expect one claim with SBB for CHF 15.00, with train TGV 9761, and your assistant gets 1 point for it. In P016, your assistant may ask up to 4 questions, because the claim depends on 2 facts that are missing from the message, and we allow 2 more.

<a id="what-you-get"></a>
## What you get

You get all of this on the Project 2 page of the course app.

- The starter code, with the tools, the practice runner `run_practice.py`, the chat page and an example system. `README.md` has the steps to start, and `TOOLS.md` has every tool, every limit and the model calls.
- The rule documents and claim forms of six railways, SBB, DB, SNCF, OUIGO, Trenitalia and Trenord. Each railway's own documents say what it pays.
- `SCOPE.md` and `RULINGS.md`. `SCOPE.md` has the trips and tickets in scope. `RULINGS.md` has our rules for our train data, the travelers' requests and the scoring, e.g., the minimum time to change trains at each station.
- Train data for the practice days, 19 to 26 October, and 36 practice requests on those days. Each practice request comes with the correct claims and the traveler's stored response to each topic, so that `ask_traveler` can answer your assistant's questions in practice runs.
- Model calls through the course app, with a budget of $20 per team for the whole project. We give your team the budget once your team is confirmed.

<a id="chat-with-your-assistant"></a>
## Chat with your assistant on your computer

You can try your assistant in the browser. In the starter code folder, run this command.

```
python3 -I chat.py --system team/system.py
```

- You can type a traveler's request yourself, and your assistant runs on it while you answer its questions. At the top of the page, you see the days of the train data, 19 to 26 October, so you know which travel dates you can use.
- You can replay a practice request, and your assistant runs on it with the stored responses. You see every tool call, the messages that your assistant sent to the model, and your score next to the correct claims.
- If no browser opens, e.g., on WSL, copy the whole address that you get, including the part from `#token=` on, into your browser.
- You stop the page with Ctrl+C. Your model calls in the chat page count against your team's budget.

<a id="chat-in-the-course-app"></a>
## Chat with your assistant in the course app

You can also chat with your assistant on the Project 2 page of the course app, in the Chat tab. Your assistant still runs on your computer, and you connect your computer to the course app with a small program, `connect.py`. We save each chat in the course app, so everyone in your team can read it again later.

<a id="connect-your-computer"></a>
### Connect your computer

1. On the Project 2 page of the course app, open the Chat tab and click "Download connect.py". Put the file in your starter code folder, `p2-starter`, next to `chat.py`.
2. Open a terminal in the starter code folder and turn the venv on with `source venv/bin/activate`. On Windows, use the WSL terminal, as for every other command.
3. Copy the two lines with `P2_BASE_URL` and `P2_TOKEN` from the "Team and token" tab into the same terminal, with your own token, as you do before a practice run.
4. Start `connect.py`.

   ```
   python3 -I connect.py
   ```
5. Once you see "Connected" in the terminal, you also see "Connected" at the top of the Chat tab. You don't need to reload the page.

Keep the terminal open while you chat. You stop `connect.py` with Ctrl+C, and if a request is running, we stop that request too.

The "Download connect.py" link is always at the top of the Chat tab. If you see "A newer connect.py is available. Download it, and run it again." above the tabs, download the new file and put it in place of the old one. Then stop `connect.py` with Ctrl+C and start it again.

<a id="send-a-request"></a>
### Send a request

You can send two kinds of requests from the Chat tab.

- Under "Your request", you type a traveler's request yourself. Your assistant runs on it, and you answer its questions to the traveler. We score only practice requests, not requests you type.
- Under "Practice request", you pick one of the 36 practice requests. If you tick "I answer the assistant's questions myself", you answer them yourself. If you leave it unticked, we answer with the practice request's stored responses. In both cases, we score your claims against the practice request's correct claims, as in `run_practice.py`.

While a request runs, you see each step of your assistant as it happens. We fold the steps between two questions into one line, and you open them with "Show steps".

- Each tool call, with its arguments and its result.
- Each model call, with the model, the tokens, the cost, the new input and the answer.
- Each call of your own functions, with its arguments and its full result, labelled "your code". We find these calls from the model calls, so a function that the model never asks for doesn't appear.
- Each question to the traveler. When you answer the questions yourself, you type each answer in the box below the chat. Your assistant waits while you type, and the waiting time doesn't count toward the time limit.
- At the end, the claims that your assistant filed or the `no_claim` call, what your code printed, any error details, the cost of the request and how much of your team's budget is left.

For a practice request, you also see your score, and next to what your assistant filed, you see the correct claims.

You can stop a request with the Stop button. When you save a file in `team/`, we build again with your next request, i.e., we run your `setup(tools)` again. To build again without changing a file, open "Run details" at the end of a request and press "Rebuild".

One chat is one request. When a request ends, you see two buttons. With "Try again", you run the same request again as a new chat, with your latest code. With "New request", you start with an empty chat. We keep the chat that ended in Past chats.

<a id="what-costs-money"></a>
### What costs money

You pay for each model call in the Chat tab from your team's Project 2 budget, as in a practice run. On the Chat tab, you see the cost of each request and how much of your team's budget is left.

By default, we use a spending limit of $0.25 for all your requests together since you started `connect.py`. We end a request before a model call that could pass the limit, so a request can end a little below $0.25, and you then see "Cost cap reached." To raise the limit, stop `connect.py` and start it with an amount, e.g., `python3 -I connect.py --max-cost-usd 1.00`.

<a id="past-chats"></a>
### Past chats

We save every chat that anyone in your team runs in the Chat tab, and they're in the Past chats tab. Each saved chat has the request, the steps, the traveler's questions and answers, the claims, what your code printed, any error details, the cost and, for a practice request, the score.

- Everyone in your team can read all of your team's saved chats.
- Only you can send requests to your computer. Your teammates connect their own computers with their own tokens.
- Course staff can read every saved chat, and they can read your chat while it runs. They can't change anything.

We save the steps in full, i.e., each tool call with its arguments and result, and each model call with its answer and the messages that were new in that call. We also save in full what your code printed and the error details. You see both at the end of the request, under "Printed output" and "Error details", in the Chat tab and in Past chats. Your teammates can read both, including the folder paths from your computer in the error details.

You can also read what your code printed and the error details in `log.jsonl`, in the log folder on your computer. You see the folder's path in the terminal when `connect.py` starts.

You can read your team's past chats without connecting your computer.

Once your team has 50 MB of saved chats, you can't start a new request in the Chat tab, and you see "Your team has used all the space for saved chats, so you can't start a new request in the chat. Please ask us on Slack." We keep all of your team's saved chats, and we save a request that is already running in full. You can still use `chat.py`.

<a id="the-chat-page-on-your-computer"></a>
### The chat page on your computer

You can still use `chat.py`, the chat page that runs on your computer. With both chat pages, your assistant runs on your computer, with the same tools, limits and costs. With `chat.py`, nobody else sees your chats and we don't save them. With the Chat tab, we save each chat for your team.

<a id="when-you-see-not-connected"></a>
### When you see "Not connected"

If you see "Not connected" at the top of the Chat tab, look at the terminal where `connect.py` runs.

- If the terminal is closed, or you stopped `connect.py`, start it again in the starter code folder. Before you start it, turn the venv on and copy the two lines with your token into the terminal again.
- If you see "Another connect.py connected with your token" in the terminal, you or a teammate started it on another computer or in another terminal. Only one `connect.py` per student can be connected. Use the other one, or start `connect.py` again in this terminal.
- If you see "We don't accept this token" in the terminal, make a new token in the "Team and token" tab, copy the two lines into the terminal again and start `connect.py` again. When you make a new token, we stop accepting your old one.
- If you see "We lost the connection to the course app" or "The course app is restarting" in the terminal, wait for "Connected again." You don't need to do anything.

If your computer disconnects while a request runs, we save the request as interrupted. As long as `connect.py` still runs, the request keeps running on your computer, and once `connect.py` connects again, you see the rest of it in the Chat tab.

If none of these helps, ask us on Slack, and copy the last lines of the terminal into your message.

<a id="model-calls-and-costs"></a>
## Model calls and costs

You can use two models, gpt-4o-mini and gpt-6-luna, and we always run gpt-6-luna at low reasoning effort. You make every model call with `tools.llm`.

We charge your practice runs and your chat page calls to your team's budget. We pay for the model calls in the quick score, the checkpoint and the final, so those runs cost your team nothing.

In our own tests, an agent loop with gpt-6-luna cost about half a cent per request, so one run on all 36 practice requests cost about 18 cents. By an agent loop, we mean a series of model calls, with tool calls between them, until the assistant files the claim.

By default, we end a practice run once it has cost $0.25, so a full run may end before the last request. To raise the limit, add an amount to the command, e.g., `--max-cost-usd 1.00`.

<a id="rules-for-your-code"></a>
## Rules for your code

You write `solve(request_text, tools)`, and you can also write `setup(tools)`. We call `setup` once per run, before the first request, so that you can read every rule document and save your index in the folder `tools.cache_dir`.

We run each call of `solve` in a new process, so nothing in memory lasts from one request to the next. Between requests, you keep only the files that `setup` wrote into the cache folder, and in `solve` you can only read them.

| Limit | Value |
| --- | --- |
| Tool calls per request | 20, including questions to the traveler, calls with an error and rejected claims |
| Model calls per request | 15 |
| Size of one model call | 200,000 characters for the messages and the tool definitions together |
| Time per request | 600 seconds, and 180 seconds in the quick score |
| Time for setup | 600 seconds, and 180 seconds in the quick score |
| Time for a whole quick score run | we start no new request after about 33 minutes |
| Cache folder | 20,000 files and folders, and 500 MB |
| Questions per request | the number of facts that the answer depends on, plus 2 |

Calls that read the rule documents don't count toward your assistant's 20 tool calls.

You can import the Python standard library, your own modules, `p2` and the packages in the starter code's `packages.txt`, and nothing else. The list has numpy, scipy, scikit-learn, rank-bm25, rapidfuzz, regex, python-dateutil and pydantic.

When we grade, we run your code with no network. You make every model call through `tools.llm`, and your code can't read files outside your own folder and the starter code.

To test under the same conditions on Linux or WSL, install bubblewrap with `sudo apt install bubblewrap` and add `--sandbox` to the practice runner. Bubblewrap is a Linux program, and with it we run your code with no network and with only the files that your code may read.

<a id="ai-tools"></a>
## AI tools

You can use AI coding tools to write your code. You can't use automatic prompt optimizers, i.e., programs that rewrite and test your prompts many times until the score goes up.

<a id="how-we-score"></a>
## How we score

We score every request the same way in the practice runner, the quick score, the checkpoint and the final.

<a id="a-request-where-a-claim-is-owed"></a>
### A request where a claim is owed

Each correct claim is worth 1 point, and you get the point only if all three of its parts are right.

- The amount is right to the cent, in the right currency.
- The train is the one whose delay caused the claim, written as one of the trains that your assistant's train searches found in the request. For a missed connection, it's the late train that the traveler arrived on.
- The assistant took the price from the message or from the traveler's answers, and it asked about every fact that the claim depends on and that's missing from the message.

<a id="a-request-where-nothing-is-owed"></a>
### A request where nothing is owed

The request is worth 1 point if the assistant does all of these.

- It looks up the traveler's train.
- It asks about the facts that the decision depends on.
- It files no claim, and it calls `tools.no_claim` with the right company.

<a id="points-we-take-off"></a>
### Points we take off

- 0.5 points for each extra or duplicate claim, and for each claim on a request where nothing is owed.
- 0.5 points for each `no_claim` call on a request where a claim is owed, or with the wrong company.
- 0.25 points for each question after the question limit.

Your total for a set never goes below 0.

<a id="hand-in"></a>
## Hand in

You hand in your `team/` folder on Gradescope as one zip file. The folder has `system.py` with `solve(request_text, tools)`, and `setup(tools)` if you wrote it, next to your own modules and files.

1. Make the zip file in the starter code folder.

   ```
   python3 -I -m zipfile -c upload.zip team
   ```
2. Check the zip file. We run the same check as on Gradescope, and then we run your assistant on two practice requests, with no model calls.

   ```
   python3 -I check_upload.py upload.zip
   ```
3. One of you uploads `upload.zip` on Gradescope and adds the other two as group members. Upload to "Project 2 quick score" for a quick score. To hand in your code, upload to "Project 2 checkpoint" before the checkpoint deadline, and to "Project 2 final" before the final deadline. For those two, we only check your files on upload.

For the checkpoint and the final, we grade your team's last upload before the deadline.

<a id="how-we-test-your-assistant"></a>
## How we test your assistant

We test your assistant at four stages.

1. Practice set. You run the 36 practice requests yourself with `run_practice.py`, and you see the score of each request and the reason for each lost point.
2. Quick score, until Thursday 12 November, 23:59. Each time you upload to "Project 2 quick score" on Gradescope, we run your assistant on 10 hidden requests. You see the score of each request, and we don't count it toward your grade.
3. Checkpoint, due Friday 6 November, 23:59. We run your assistant on about 30 new requests, with train data from later days, only for the six railways in the starter code.
4. Final, due Thursday 12 November, 23:59. We run your assistant twice on more than 100 new requests and average the two scores. More than half of the points are on railways that aren't in the starter code, and you first see their rule documents and claim forms in our run. We add their rule documents before we call your `setup`, so your index can cover them.

When we grade your code, we pay for its model calls, up to a spending limit. The limit is $0.02 per request in the checkpoint and the final, e.g., $2.00 for 100 requests, and it covers all the requests together. In the quick score, the limit is $0.10 for each upload. If your code reaches the limit, we stop grading, and every request we haven't run yet gets 0 points.

You get no late days on the checkpoint or on the final.

<a id="teams"></a>
## Teams

You work in a team of three, and you can keep your Project 1 partner. You pick two classmates on the Project 2 page of the course app, and you're a team once both of them confirm. There is no deadline for teams.

Once your team is confirmed, we give your team its $20 model budget, and you can make Project 2 model calls. Each of you makes your own Project 2 token.

To change your team, ask us on Slack.

<a id="grading"></a>
## Grading

Project 2 is 30% of your course grade. Half of your Project 2 grade comes from your team's work, and the other half comes from your own understanding.

<a id="your-teams-work-50-points"></a>
### Your team's work, 50 points

These points come from your team's scores in the checkpoint and the final. We announce how we turn the scores into points later.

<a id="your-own-understanding-50-points"></a>
### Your own understanding, 50 points

You explain your team's code in a short walkthrough on your own, with your code open. The walkthrough is pass or fail. If you pass on your first try, you earn 50 points. If you don't pass, you get one more try, and if you pass then, you earn 25 points. We announce the walkthrough times later.

<a id="dates"></a>
## Dates

| Date | What happens |
| --- | --- |
| Fri 30 Oct | Project 2 starts. |
| Until Thu 12 Nov, 23:59 | You can upload to "Project 2 quick score" on Gradescope. We don't grade these uploads. |
| Fri 6 Nov, 23:59 | The checkpoint is due, with no late days. |
| Wed 11 Nov, in class | We share the checkpoint results. |
| Thu 12 Nov, 23:59 | The final is due, with no late days. |
| Fri 13 Nov, in class | Teams present their Project 2 systems. |

---

Engineering AI Systems · Università della Svizzera italiana · Fall 2026 · [Course page](https://www.composablesystems.org/courses/engineering-ai-systems/fa2026/)
