# Using the API and the chat tools

SELDON answers questions about its stored forecasts in two ways: a read-only
REST API under `/api/v0/`, and an MCP endpoint at `/mcp` for chat assistants.
Both read the same data and give the same facts. Both follow the
[SCiMMA Agent Response Contract](https://github.com/scimma/agent-response-contract),
need no sign-in, and are previews: responses may still change.

Neither runs a model on photometry you supply. For that, see
[Running a forecast](running-a-forecast.md).

## REST

`/api/v0/openapi.json` describes every route, parameter and response member.
`/api/v0/service` describes the deployment: its live models and their classes,
its brokers, and the limits in force. The two routes made for questions are:

```console
$ curl -s 'http://localhost:8000/api/v0/class-search?class=SNIIn&limit=10'
$ curl -s 'http://localhost:8000/api/v0/forecasts?dia_object_ids=170019696011640884'
```

Things a client should know:

- **Identifiers are text.** A `diaObjectId` is larger than the numbers JSON
  readers hold exactly, so it is a string in every response.
- **One ranked list per model.** A class search never merges the models'
  lists: their probabilities are uncalibrated and not comparable.
- **Read `caveats`.** Every successful response has them, and each model's
  outcome has its own.
- **An error says whether to retry.** Its body has `code`, `message` and
  `retryable`. On `busy`, wait the seconds in `Retry-After`.

## Chat assistants

The page `/connect` on the website gives the address and the steps for Claude
and ChatGPT. The tools are:

| Tool | Question it answers |
|---|---|
| `get_object_forecasts` | What do the models say about these objects? |
| `find_top_objects_for_class` | Which objects score highest for this class? |
| `summarize_model_performance` | How are the models doing? |
| `describe_seldon` | What is SELDON, and what can it not answer? |

A chat answer is shorter than the REST one. When something is left out, the
answer's `shortened` list says what, how much there was, and the REST request
that gives the rest.

To try the endpoint without an assistant, use the MCP Inspector:

```console
$ npx @modelcontextprotocol/inspector --cli --server-url http://localhost:8000/mcp \
    --transport http --method tools/list
```

## Settings

All are environment variables. An empty one means the default. A value that
makes no sense stops the process at startup, naming the variable.

| Variable | Default | What it sets |
|---|---|---|
| `SELDON_PUBLIC_BASE_URL` | none | The address the service is reached at, used in links. The web server does not start without it. Pages of other sites may not call `/mcp`. |
| `SELDON_DESCRIBED_BROKERS` | empty | The brokers the service description names, comma-separated. |
| `SELDON_API_LOOKUP_MAX_OBJECTS` | 100 | Most objects in one REST lookup. |
| `SELDON_MCP_LOOKUP_MAX_OBJECTS` | 20 | Most objects in one chat lookup. |
| `SELDON_API_CLASS_SEARCH_DEFAULT` | 10 | REST class search results per model when none is asked for. |
| `SELDON_API_CLASS_SEARCH_MAX` | 50 | Most REST class search results per model. |
| `SELDON_MCP_CLASS_SEARCH_DEFAULT` | 10 | The same default in chat. |
| `SELDON_MCP_CLASS_SEARCH_MAX` | 20 | The same maximum in chat. |
| `SELDON_API_MAX_NIGHTS` | 31 | Longest night range over REST. |
| `SELDON_MCP_MAX_NIGHTS` | 31 | Longest night range in chat. Keep it at or below `SELDON_API_MAX_NIGHTS`, or the REST links in chat answers are refused. |
| `SELDON_MCP_RESULT_MAX_CHARACTERS` | 140000 | Most characters in one chat answer, at least 20000. Claude cuts off at about 150000. |
| `SELDON_API_PAGE_MAX` | 200 | Largest page of a REST list, at least 100. |
| `SELDON_HEAVY_REQUEST_LIMIT` | 2 | Class searches, REST lookups of several objects, and chat lookups and performance reports that may run at once. Keep it below `GUNICORN_WORKERS`, so that a worker is left for the pages. |
| `SELDON_TOOL_CALL_RECORDING` | true | Whether chat tool calls are recorded. |
| `SELDON_TOOL_CALL_RETENTION_DAYS` | 90 | Days a record is kept, at least 31. Set it on the `summarize_nights` job, which deletes the old ones, and on the web server, whose `/connect` page states it. |

The broker cuts in the service description come from the consumer's variables
(see [Running the alert consumer](running-the-alert-consumer.md)). If you
change one for the consumer, set it on the web server too.

Class searches read a table that `manage.py summarize_nights` refreshes. Until
its first complete run they answer `service_unavailable`.

## Reading the tool-call records

Each chat tool call leaves a row with the time, the tool, its arguments, the
number of results, the outcome and the time taken. Nothing in it says who
asked. In any container of the service image, with the database reachable:

```console
$ python manage.py tool_calls --days 30 --recent 20
```

It prints the calls per tool and outcome with their median time, then the
newest calls with their arguments.
