# S7-Skills，Subagent，MCP
在前面6个阶段我们做完了单个智能体所有的功能，不过对于一个智能体，我们可能会让其拥有一些预设能力，这样就不用每次都把需要调用的工具与命令词告诉它
然后是虽然我们可以让agent自主安排创建note，但如果是一个复杂的分步任务仍然只能靠智能体切换来扮演不同角色
最后是我们虽然拥有自己的工具列表，但不可能将所有工具内化在智能体中，对于外部的更多工具得有另一种调度策略

## Skills
### tui中输入skill，skill的初步认识
作者是用这样的代码来测试skill的
`/orchestrate 对 core/runner.py 做一轮重构分析和代码审查`
当我们输入/之后，除了compact压缩命令，也存在其他的选项
![](vx_images/289842855657950.png)

当然我们也可以试试其他的`/summarize  帮我简单总结一下以上问题`
效果是在session中生成当前对话的总结性note


其读取与识别的过程在SessionManager中的添加了一段(如果你还记得lock函数中锁住的代码部分)

```
manager.py
if content.startswith("/"):
                parts = content[1:].split(None, 1) #去掉斜杠后的部分
                skill_name = parts[0] #skill名称
                arguments = parts[1] if len(parts) > 1 else "" #后续命令
                skill = self._skill_loader.resolve(skill_name)
```
然后我们再来了解一下skill实例的组成
```
loader.py
class Skill:
    name: str
    description: str
    system_prompt_template: str
    allowed_tools: list[str] = field(default_factory=list)
```

由名字，描述，系统提示词，工具白名单构成，这是在项目中的skill类，对应这个skill需要获取到markdown文档形式的skill，对于上面的命令对应以下文档
存储在skills中的builtin中的summarize.md
![](vx_images/421616701242126.png)

其实作者也说明了skill其实就是一个可复用的system prompt模板，加上一份工具白名单

然后在skills/loader.py中对应调用resolve函数
```
 def resolve(self, name: str) -> Skill | None:
        for path in self._search_paths(name):
            # 如果对应候选有真实文件存在
            if path.exists():
                try:
                    return _parse_skill_file(path)
                except Exception:
                    return None
        return None
```
_search_paths(name)会选取可能存在对应skill的位置
包括三个部分 项目本地 ， 用户全局 ， 内建
```
dirs = [
            Path(".kama/skills"),   #项目本地
            Path("~/.kama/skills").expanduser(), # 用户全局
            self._BUILTIN_DIR, # 内建
        ]
```

如果文件存在，就会调用`_parse_skill_file(path)`返回封装好的skill实例
接下来回到manager.py，继续执行剩下的部分
```
if skill is not None:
                    # 将对应$ARGUMENTS替换为用户输入的后续命令，作为新输入的goal
                    goal = self._skill_loader.render_prompt(skill, arguments)
                    # 作为未经替换的完整模板
                    system_prompt_override = skill.system_prompt_template
                    tool_whitelist = skill.allowed_tools or None
                    await self._bus.publish(
                        SkillInvokedEvent(
                            skill_name=skill_name,
                            arguments=arguments,
                            run_id=run_id,
                            ts=_now(),
                        )
                    )
```

### run_and_capture的变化
当我们调用skill后其实就只是动了三个部分：goal,system_prompt_override，tool_whitelist
然后增加了对于run_and_capture中调用参数
```
await runner.run_and_capture(
                goal,
                run_id=run_id,
                session=session,
                store=self._store,
                system_prompt_override=system_prompt_override,
                tool_whitelist=tool_whitelist,
            )
```

回到tansport/runner.py中
对于前两者，加入到了上下文中
```
# 上下文新增了系统提示词覆盖部分，如果调用了/skill时，会出现系统提示词覆盖与更改后的goal
        context = ExecutionContext(
            run_id=run_id,
            goal=goal,
            max_steps=self._config.agent.max_steps,
            prefill_messages=history,
            session_notes=notes,
            global_context=global_ctx,
            project_context=project_ctx,
            system_prompt_override=system_prompt_override,
        )
```
而对于工具白名单则加入到工具注册表中
```
registry = self._build_registry(
                    task_manager,
                    session=session,
                    store=store,
                    run_id=run_id,
                    provider=provider,
                    bus=bus,
                    child_runs_dir=child_runs_dir,
                    session_id=session_id_str,
                    tool_whitelist=tool_whitelist,
                )
```


对于这里的_build_registry发生了变化，因为我们现在会过一遍工具白名单，只有工具白名单中存在(或者工具白名单不存在时)才会允许注册对应工具
```
# 构建工具注册表，注入 TaskManager（任务工具共享同一实例）；可选注入 SpawnAgentTool
    def _build_registry(
        self,
        task_manager: TaskManager,
        *,
        session: Session | None = None,
        store: SessionStore | None = None,
        run_id: str | None = None,
        provider: LLMProvider | None = None,
        bus: EventBus | None = None,
        child_runs_dir: Path | None = None,
        session_id: str = "",
        tool_whitelist: list[str] | None = None,
    ) -> ToolRegistry:
        # 当白名单中有内容则转换成集合，否则如果白名单是None或者空则设置为None
        allowed: set[str] | None = set(tool_whitelist) if tool_whitelist else None
        # 当白名单为None时不设置限制，否则筛选在白名单中的
        def _ok(name: str) -> bool:
            return allowed is None or name in allowed

        registry = ToolRegistry()
        # 将之前的八个工具通过筛选后加入到工具列表中
        for t in [ReadFileTool(), BashTool(), WriteFileTool(), ListDirTool()]:
            if _ok(t.name):
                registry.register(t)
        for t in [
            TaskCreateTool(task_manager),
            TaskUpdateTool(task_manager),
            TaskListTool(task_manager),
            TaskGetTool(task_manager),
        ]:
            if _ok(t.name):
                registry.register(t)
        # 满足会话条件时加入notes工具
        if session is not None and store is not None and run_id is not None:
            note_tool = NoteSaveTool(store, session.id, run_id)
            if _ok(note_tool.name):
                registry.register(note_tool)
        # 创建子agent与查询子agent结果的工具注册
        if provider is not None and bus is not None and run_id is not None:
            runs_dir = child_runs_dir or self._runs_dir
            if _ok("spawn_agent"):
                registry.register(
                    SpawnAgentTool(
                        provider=provider,
                        parent_bus=bus,
                        parent_run_id=run_id,
                        permission_manager=self._permission_manager,
                        max_steps=self._config.agent.max_steps,
                        task_registry=self._task_registry,
                        runs_dir=runs_dir,
                        session_id=session_id,
                        depth=0,
                    )
                )
            if _ok("agent_result"):
                registry.register(AgentResultTool(self._task_registry))
            # 注册MCP外部工具
        if self._mcp_manager is not None:
            for mcp_tool in self._mcp_manager.get_tools():
                if _ok(mcp_tool.name):
                    registry.register(mcp_tool)
        return registry
```
作者也说明，如果skill中写明没有对应工具，那绝无可能调用这个工具，这样做的好处就是限制LLM越界，不过如果skill写得不好很可能因为缺少工具而调用失败
![](vx_images/175193584763430.png)

咳咳，不过还是强调一下，这个allowed-tools是一个可选字段，一般市面上的skill不常写工具列表，因为不同的agent内部的工具与对工具的支持都不太一样

稍微提一嘴的是，如果是正常session对话中，goal是完全不会使用到的，我们的对话上下文是prefill_messages，只要当调用了原本无session时的对话，也就是直接调用run函数时才会使用到goal，这样可能会有一点点问题是，goal作为原本的goal+系统提示词中`$ARGUMENTS`的替换，这样的运行时会重复提交两份系统提示词上去(尽管两份提示词有替换`$ARGUMENTS` 的两个版本),不太清楚作者的意图了

### 代入到loop中的变化呢
所以我们会将context和受到白名单筛选的registry代入带loop.run（）中，又会发生什么呢
对于调用的system_prompt多了这样一行
![](vx_images/11702368252912.png)

作者也说明了为什么是覆盖掉基础的系统提示词而不是追加，因为系统提示词主要说明了扮演身份，比如我们的summarize中是这样的
```
你是一位技术写作专家。请将当前对话内容整理成一份简洁的人类可读摘要，方便日后回顾。

摘要内容包括：
1. 本次 session 的主要目标
2. 完成的关键步骤（只记录有实质意义的操作，跳过探索性尝试）
3. 最终结论或产出物
4. 遗留问题或下次继续的起点（如有）

格式要求：
- 使用 Markdown
- 简洁克制，总长不超过 500 字
- 用第三人称描述（"Agent 分析了..."）

完成摘要后，用 note_save 工具将摘要保存到 session notes，key 为 "session_summary"。

$ARGUMENTS
```

这和基础系统提示词中的
```
"You are a helpful AI assistant. "
 "Use the available tools to complete the user's goal. "
 "When the goal is fully achieved, respond with a final answer "
 "and do not call any more tools."
```
显然是存在一些冲突的，所以最终选择让调用不同/skill的对话扮演不同身份，因为我们早就知道LLM本身是无状态的
所以我们才会利用系统提示词理解当前身份

所以有趣的结论是，skil的识别，加载与解析都发生在智能体也就是我们这个项目中，LLM只会接收到处理后的提示词，消息和工具schema，根本不会知道用户是否调用了skill(当然LLM可以看到session历史，它或许可以通过这个猜到系统提示词更换了，从而猜测skill的调用)

## Subagent
### 像调用工具一样创建子智能体
在skill中的orchestrate.md中强调了一个新的工具叫做spawn_agent，其可以让任务变成多智能体协作完成，当然我们也可以试着用其他例子完成
![](vx_images/490354076443869.png)

当然deepseek能懂这些网络梗有点意外的

我们在之前构建工具注册表`_build_registry`时看到了对应的工具注册
```
# 创建子agent与查询子agent结果的工具注册
        if provider is not None and bus is not None and run_id is not None:
            runs_dir = child_runs_dir or self._runs_dir
            if _ok("spawn_agent"):
                registry.register(
                    SpawnAgentTool(
                        provider=provider,
                        parent_bus=bus,
                        parent_run_id=run_id,
                        permission_manager=self._permission_manager,
                        max_steps=self._config.agent.max_steps,
                        task_registry=self._task_registry,
                        runs_dir=runs_dir,
                        session_id=session_id,
                        depth=0,
                    )
                )
            if _ok("agent_result"):
                registry.register(AgentResultTool(self._task_registry))
```

我们先来看这个工具的需要参数
```
core/subagent/tool.py
class SpawnAgentParams(BaseModel):
    model_config = ConfigDict(extra="ignore") #忽略未定义额外字段
    description: str # 子任务简短描述
    prompt: str # 子任务完整描述，包含所有上下文信息
    run_in_background: bool = False # 是否后台运行，True 则立即返回 run_id
    subagent_type: str = "" # 子智能体角色名称
```

然后对于`SpawnAgentTool`类中也是一样，前面的name、description、input_schema都是给LLM看的，真正获取参数的部分在` params_model = SpawnAgentParams`

对于工具我们有标准格式，也就是调用invoke函数，这部分有点长，我们先看一部分
```
        # 参数校验
        p = SpawnAgentParams.model_validate(params)

        # 不允许过度嵌套
        if self._depth >= 2:
            return ToolResult(
                content="Subagent nesting limit (2) reached; cannot spawn further subagents.",
                is_error=True,
                error_type="runtime_error",
            )

        profile: AgentProfile | None = None
        if p.subagent_type:
            profile = _profile_loader.load(p.subagent_type)

        # 子智能体的 run_id重新分配，不与父智能体冲突，子智能体的上下文也独立于父智能体
        child_run_id = new_run_id()
        child_context = ExecutionContext(
            run_id=child_run_id,
            goal=p.prompt,
            max_steps=self._max_steps,
            system_prompt_override=profile.system_prompt if profile else None,
        )

        # 事件总线也独立于父智能体，父智能体不会向子智能体转发
        child_bus = EventBus()

        # 将子 bus 所有事件桥接到父 bus，TUI 据此渲染嵌套进度
        #通过桥接，子智能体的事件可以被父智能体监听到
        async def _bridge(event: BaseModel) -> None:
            await self._parent_bus.publish(event)

        child_bus.subscribe(_bridge)
```

作者也说明了，创建subagent时，有独立的run_id,ExecutionContext(包括其中由LLM给出的prompt，以及可能获取到的system_prompt_override)和独立的事件总线

### subagent_type 所扮演的角色？
参数中有一个参数叫做subagent_type,它决定了subagent会扮演什么角色，其实现在这里开始
`if p.subagent_type:
            profile = _profile_loader.load(p.subagent_type)`
这会根据对应的`subagent_type`去读取对应位置中的toml信息，实现过程就不详细解释了，作者实现了三个角色配置

- planner（规划者）：分析目标、读取项目、拆解步骤，给出预期产出和成功标准。工具包括读文件、列目录、创建和更新任务，没有 bash 或写文件工具。
- executor（执行者）：按计划修改文件、执行命令并汇报结果。拥有 bash、读写文件、列目录、更新和列出任务的工具。
- reviewer（审查者）：检查实际产出，评估目标达成度、质量、遗漏和风险。拥有读文件、列目录和 bash；“不修改内容”由提示词要求，bash 本身仍可能执行写操作。

其存储在core/agent/builtin
举例其中一个
```
[agent]
description = "规划 agent：分析目标并拆解为有序子任务，禁止执行任何修改操作"
system_prompt = """
你是规划专家。你的唯一职责是分析目标、理解约束、制定清晰的执行计划。

原则：
- 只读取文件和目录，不修改任何内容
- 不编写代码，不执行 bash 命令（除非只读查询）
- 输出是给后续执行 agent 看的，要足够具体和可操作

输出格式（有序列表）：
1. [步骤描述] — 预期产出：[具体产出物或状态]
2. ...

每步包含：做什么、为什么、成功标准是什么。
"""
allowed_tools = ["read_file", "list_dir", "task_create", "task_update"]
model = "claude-sonnet-4-6"

```

怎么样，是不是和我们的skill很类似？
![](vx_images/252157590647197.png)

在这里我们会获取覆盖系统提示词，我们在skill部分了解到其可以替代原本的系统提示词
![](vx_images/293504641873804.png)

这里也上传了profile，构建工具注册表的实现与runner.py中的很类似，如果存在allowed_tools就需要筛选，否则都允许通过，并且也注意到，如果allowed_tools没有限制，是允许子智能体创建子智能体的，不过有深度限制

不过很可惜的是，虽然我们确实实现了name.descirption,model的读取逻辑，但并没有实际作用
![](vx_images/414966528066751.png)

### 子智能体事件汇流
之前我们提及了subagent拥有独立的事件总线，不过父智能体仍然需要获取子智能体的信息，我们想要实现的效果是，父智能体可以监听到子智能体的信息，但子智能体并不能知道外界发生了什么，就像是老实的小朋友会汇报今天发生了什么，但并不知道家长做了什么
```
#通过桥接，子智能体的事件可以被父智能体监听到
        async def _bridge(event: BaseModel) -> None:
            await self._parent_bus.publish(event)

        child_bus.subscribe(_bridge)
```

实现逻辑就是这段订阅，通过调用_bridge，让父事件总线可以发布子事件总线中收到的任务

事件的传递逻辑接近于
```
子事件->子总线->子总线中的其他订阅函数
             |
             ->_bridge父总线发布函数->父总线中的其他订阅函数       
```

当然作者也画了张很好理解的图，也可以去看看

### 后台子agent与后台子agent查询结果
前面我们设置了参数`run_in_background`如果为true就允许后台运行，这主要是为了加速不同非依赖的任务

在正常运行时`run_in_background`为false我们会执行下面一段参数
```
# 否则执行前台阻塞模式：运行子智能体，写事件文件，发布完成事件，返回结果

        async with EventWriter(child_run_path / "events.jsonl") as writer:
            writer.subscribe(child_bus)
            await child_loop.run(child_context)

        await self._parent_bus.publish(
            SubagentFinishedEvent(
                run_id=child_run_id,
                parent_run_id=self._parent_run_id,
                status=child_context.status,
                ts=_now(),
            )
        )

        if child_context.status == "success":
            return ToolResult(
                content=child_context.result or "Subagent completed with no text output."
            )
        return ToolResult(
            content=(
                child_context.result
                or f"Subagent failed (status={child_context.status}, reason={child_context.reason})"
            ),
            is_error=True,
            error_type="runtime_error",
        )
```

复用父智能体的provider，实现agentloop，然后等待任务完成后交给父智能体

如果`run_in_background`为true表示启用后台任务，则会执行下面的代码
```
if p.run_in_background:
            task: asyncio.Task[None] = asyncio.create_task(
                self._run_background(
                    child_loop, child_context, child_bus, child_run_path, child_run_id
                )
            )
            self._task_registry.register(child_run_id, task, child_context)
            return ToolResult(
                content=(
                    f"Subagent started in background. run_id={child_run_id}. "
                    f"Use agent_result(run_id='{child_run_id}') to retrieve result."
                )
            )
```

这里就会创建后台任务，然后直接返回run_id

实现的函数与上面前台阻塞模式的代码没什么区别

不过关键就在于因为我们已经return，失去了和父智能体联系的通道，所以仍需要有一个工具来实现查询子智能体结果AgentResultTool,其参数只有一个run_id，凭借run_id我们可以查询到对应的异步任务以及它的上下文
```
 # 查询指定 run_id 的后台任务状态，返回结果或错误
    async def invoke(self, params: dict[str, object]) -> ToolResult:
        p = AgentResultParams.model_validate(params)
        # task_registry 维护了 run_id -> (task, context) 的映射，便于查询后台任务状态
        entry = self._task_registry.get(p.run_id)
        # 没有查询到对应的后台任务，说明 run_id 不存在或不是后台 subagent
        if entry is None:
            return ToolResult(
                content=f"Unknown run_id: {p.run_id}. Only background subagents can be queried.",
                is_error=True,
                error_type="runtime_error",
            )
        # 获取任务和上下文，判断任务状态并返回结果
        task, context = entry
        if not task.done():
            return ToolResult(content="still running")
        if task.cancelled():
            return ToolResult(
                content="Subagent was cancelled.", is_error=True, error_type="runtime_error"
            )
        # 检查抛出异常
        exc = task.exception()
        if exc is not None:
            return ToolResult(
                content=f"Subagent raised an exception: {exc}",
                is_error=True,
                error_type="runtime_error",
            )
        return ToolResult(content=context.result or "Subagent completed with no text result.")
```
各位可能不太清楚这个_task_registry，这是一个字典，是对应run_id->（task，context）的映射，可以查看subagent/registry

```
# 关键结构是run_id -> (task, context) 的映射，便于在 daemon 退出时批量取消所有后台任务
class BackgroundTaskRegistry:
    def __init__(self) -> None:
        self._tasks: dict[str, tuple[asyncio.Task[None], ExecutionContext]] = {}

    # 注册一个后台任务及其执行上下文
    def register(
        self,
        run_id: str,
        task: asyncio.Task[None],
        context: ExecutionContext,
    ) -> None:
        self._tasks[run_id] = (task, context)

    # 查询后台任务及其上下文；不存在时返回 None
    def get(self, run_id: str) -> tuple[asyncio.Task[None], ExecutionContext] | None:
        return self._tasks.get(run_id)

    # 返回所有已注册的 (task, context) 对，用于 daemon 退出时批量清理
    def all(self) -> list[tuple[asyncio.Task[None], ExecutionContext]]:
        return list(self._tasks.values())
```

一些后话是，这一套机制其实有小问题就是这里的agent_result，相信各位学过异步编程的就会理解，这里实际上是在轮询子智能体，也就是父智能体根本无法精准猜测子智能体会执行多久，它需要对每一个子智能体负责查询，当然肯定有更好的解决方法，这些就交给各位了( •̀ ω •́ )✧

### 子智能体？子任务？子运行？
其实我在学习子智能体时就像吐槽这一点了，我们的运行方式并不像是造出了一个子智能体，这一切调用原理更像是将创建run与loop运行的逻辑封装成一个工具，然后供LLM选择，如果你认同这个项目的核心逻辑就是run与其中的agentloop就是所谓智能体的话，可以认为这是一个子智能体
不过比如我们要智能体执行三个并行的任务这种命令，看起来只是进入了三次不同的run，拥有各自的上下文与run_id，这可能更像是一个大型任务的子任务，或者交给无状态的LLM不同的提示词与工具白名单。嘛，名字是别人定的，只是在学习时觉得子智能体或许编造地太高大上了，或许子任务或者子运行又太low了吗？毕竟ai时代总是喜欢造很多新词

## MCP
### 关于连接流程
作者在这部分说明的有点简陋，所以我希望重新整理好完整的流程，首先我们会从core/app.py中进入
执行这段代码
```
#MCP 服务器管理器：启动所有配置的 MCP 服务器
self._mcp_manager = McpServerManager()
if self._config.mcp.servers:
   logger.info("mcp: starting %d server(s)", len(self._config.mcp.servers))
   # 启动所有配置的 MCP 服务器
   await self._mcp_manager.start_all(self._config.mcp.servers)
```

通过这个`start_all`函数启动所有配置好的mcp服务，并且交给_mcp_manager
对于`start_all`在mcp/server.py中实现
```
# 依次连接每个 MCP server，发现工具后缓存供后续 registry 使用；失败时记录日志并跳过
    async def start_all(self, servers: list[McpServerConfig]) -> None:
        for cfg in servers:
            try:
                # 根据配置连接
                client = await self._connect(cfg)
                # 获取对方的工具列表
                tool_defs = await client.list_tools()
                # 将每个工具封装为 McpTool 并缓存
                for tool_def in tool_defs:
                    self._tools.append(McpTool(client, cfg.name, tool_def))
                self._clients[cfg.name] = client # 保存连接
                log.info(
                    "mcp: server '%s' connected, %d tool(s) discovered",
                    cfg.name, len(tool_defs),
                )
            except Exception:
                log.exception("mcp: server '%s' failed to start, skipping", cfg.name)
```

#### _connect(cfg)部分
首先我们先看配置连接部分，大体思路就是获取到两段的读端与写端，并且完成初始化操作
```
 # 根据 transport 类型建立连接
    async def _connect(self, cfg: McpServerConfig) -> McpClient:
        client = McpClient()
        # 根据 transport 类型建立连接，有两种类型
        if cfg.transport == "stdio":
            if not cfg.command:
                raise ValueError(f"mcp server '{cfg.name}': stdio transport requires 'command'")
            await client.connect_stdio(cfg.command, cfg.args, cfg.env or None)
        elif cfg.transport == "tcp":
            await client.connect_tcp(cfg.host, cfg.port)
        else:
            raise ValueError(f"mcp server '{cfg.name}': unknown transport '{cfg.transport}'")
        return client
```

根据transport的类型来选择后续调用的连接函数，
在app.py中读取配置的代码为`self._config = get_config()`其会在.kama/config.toml这种读取
各位可以在这里自行添加需要的MCP

```
# 从项目根目录启动 kama-core，自动连接本地演示 MCP 服务器。
[[mcp.servers]]
name = "demo"
transport = "stdio"
command = ".venv/bin/python"
args = ["scripts/mcp_demo_server.py"]

```

##### 关于stdio部分
我们先来看第一种连接,其位于client.py中
```
# 启动 stdio 子进程并完成 MCP initialize 握手
    async def connect_stdio(
        self,
        command: str,
        args: list[str],
        env: dict[str, str] | None = None,
    ) -> None:
        import os
        merged_env = {**os.environ, **(env or {})}
        # 建立通信通道
        self._proc = await asyncio.create_subprocess_exec(
            command, *args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=merged_env,
            limit=self._STREAM_LIMIT,
        )
        # 读端和写端分别对应子进程的 stdout 和 stdin
        self._reader = self._proc.stdout
        self._writer_proc = self._proc.stdin
        # 标记连接方式
        self._transport = "stdio"
        # 后台持续读取 stderr，防止管道缓冲区满导致子进程阻塞
        self._stderr_task = asyncio.create_task(self._drain_stderr())
        await self._initialize()
```

关键就在于建立连接通道，获得了写端与读端两个管道，然后进一步调用初始化函数`self._initialize()`
```
# 发送 initialize 请求完成 MCP 握手
    async def _initialize(self) -> None:
        # 发送初始化请求，包括请求方法名，协议版本，支持的功能和客户端信息
        await self._call("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "kama-claude", "version": "0.1"},
        })
        # 等待通知初始化完成
        await self._notify("notifications/initialized", {})
```
 
##### 关于JSON-RPC的格式
对于MCP的格式有具体的要求，在这个网页中有官方的明确定义[https://modelcontextprotocol.io/specification/2024-11-05/server/tools](https://modelcontextprotocol.io/specification/2024-11-05/server/tools)
举例其中的一个json-rpc
```
{
  "jsonrpc": "2.0",
  "id": 1,
  "method": "tools/list",
  "params": {
    "cursor": "optional-cursor-value"
  }
}
```
- jsonrpc:使用的JSON-RPC版本
- id:请求编号，用来匹配响应
- method：要求对方执行的方法
- params:传给这个方法的参数

然后我们回到初始函数中调用的_call，看看它是怎么构造请求方法的
![](vx_images/275462171203775.png)

我们输入的参数是
`await self._call("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "kama-claude", "version": "0.1"},
        })`
        
因此对于jsonrpc的结构应该是
```
{
  "jsonrpc": "2.0",
  "id": req_id,
  "method": "initialize",
  "params": {
    "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "kama-claude", "version": "0.1"},
  }
}
```

很好理解吧，所谓MCP和工具调用的区别就是通过管道或者TCP来通信
```
async def _call(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        # 为每次请求生成唯一的请求 id，并构造 JSON-RPC 请求对象
        self._id += 1
        req_id = self._id
        req_id_str = str(req_id)
        # 构造请求消息
        request = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}
        # 加入协程锁
        async with self._lock:
            # 根据 transport 类型发送请求，并持续读取服务器消息
            await self._write_line(json.dumps(request))
            while True:
                line = await self._read_line()
                try:
                    msg = json.loads(line) # 解析成 JSON 对象
                except json.JSONDecodeError:
                    log.debug("mcp: ignoring non-JSON line: %r", line[:200])
                    continue
                msg_id = msg.get("id")
                if msg_id is None:
                    # server-initiated notification，忽略
                    log.debug("mcp: received server notification: %s", msg.get("method"))
                    continue
                # 匹配本次请求，提前其中结果部分
                if str(msg_id) == req_id_str:
                    if "error" in msg:
                        err = msg["error"]
                        raise McpToolError(
                            f"{err.get('message', str(err))} (code={err.get('code')})"
                        )
                    result: dict[str, Any] = msg.get("result", {})
                    return result
```

所以完成的_call结构也就是读取循环，知道读取到我们想要的req_id_str，然后提取其中result部分的结果

对应后面的`await self._notify("notifications/initialized", {})`也就是同样的逻辑，通过JSONRPC发送另一种方法与参数
```
async def _notify(self, method: str, params: dict[str, Any]) -> None:
        notification = {"jsonrpc": "2.0", "method": method, "params": params}
        await self._write_line(json.dumps(notification))
```

##### 关于tcp部分
最后我们讨论另一种tcp连接
```
# 通过 TCP 连接到 MCP server 并完成 initialize 握手
async def connect_tcp(self, host: str, port: int) -> None:
        self._reader, tcp_writer = await asyncio.open_connection(host, port, limit=self._STREAM_LIMIT)
        self._tcp_writer = tcp_writer
        self._transport = "tcp"
        await self._initialize()
```

这里的reader与writer我们就很熟悉了，这是socket高度封装的高层流对象，我们之前在前置知识中讲到过

### list_tools和余下部分
讲了上面这么长居然只是一行代码？不过后面的部分不算难
![](vx_images/446479040567621.png)

在这之前我们先看看McpToolDef的数据结构
```
@dataclass
class McpToolDef:
    name: str
    description: str
    input_schema: dict[str, Any] = field(default_factory=dict)
```
很简单，就是提供给LLM的三要素
接着看看获取工具列表的函数
```
 # 列出 MCP server 提供的工具定义
    async def list_tools(self) -> list[McpToolDef]:
        # 发出请求类型为 "tools/list" 的 JSON-RPC 请求，参数为空字典
        response = await self._call("tools/list", {})
        tools = []
        # 将返回的工具列表转换为 McpToolDef 对象，并添加到 tools 列表中
        for t in response.get("tools", []):
            tools.append(McpToolDef(
                name=t.get("name", ""),
                description=t.get("description", ""),
                input_schema=t.get("inputSchema", {}),
            ))
        return tools
```
对于获取的reponse可能结构为
```
{
  "jsonrpc": "2.0",
  "id": 1,
  "result": {
    "tools": [
      {
        "name": "get_weather",
        "description": "Get current weather information for a location",
        "inputSchema": {
          "type": "object",
          "properties": {
            "location": {
              "type": "string",
              "description": "City name or zip code"
            }
          },
          "required": ["location"]
        }
      }
    ],
    "nextCursor": "next-page-cursor"
  }
}
```

然后对其封装为上述结构的McpToolDef
接着再封装为McpTool
![](vx_images/265577336182542.png)

#### 关于McpTool
其初始化也就是下面，在mcp/tool.py中
```
# 初始化 MCP 工具包装器，工具名以 server_name__ 为前缀防止命名冲突
    # 其结构为 {server_name}__{tool_def.name}
    def __init__(self, client: McpClient, server_name: str, tool_def: McpToolDef) -> None:
        self._client = client
        self._server_name = server_name
        self._tool_def = tool_def
        self.name = f"{server_name}__{tool_def.name}"
        self.description = tool_def.description or f"MCP tool from {server_name}"
        self.input_schema: dict[str, Any] = (
            tool_def.input_schema or {"type": "object", "properties": {}}
        )
```

作者也说明这样的定义是为了防止命名冲突

接下来对于start_all就只有写入日志与保存连接与异常处理了，但MCP还没有结束，让我们继续看下来吧

### 像调用内部工具一样调用McpTool
我们可以继续看下面的调用方式
```
# 调用 MCP server 上的工具，连接不可用或工具执行失败时返回 is_error=True
    async def invoke(self, params: dict[str, object]) -> ToolResult:
        try:
            content = await self._client.call_tool(self._tool_def.name, dict(params))
            return ToolResult(content=content)
        except McpServerUnavailableError as exc:
            return ToolResult(
                content=f"mcp server '{self._server_name}' unavailable: {exc}",
                is_error=True,
                error_type="runtime_error",
            )
        except McpToolError as exc:
            return ToolResult(
                content=f"mcp tool '{self.name}' error: {exc}",
                is_error=True,
                error_type="runtime_error",
            )
        except Exception as exc:
            return ToolResult(
                content=f"mcp tool '{self.name}' unexpected error: {exc}",
                is_error=True,
                error_type="runtime_error",
            )
```

除开异常处理，最关键的就是调用了call_tool函数，这段函数表示发出了tool/call信息，也就是调用工具并且等待返回结果
```
# 调用 MCP server 上的工具，返回所有 text 内容拼接；连接异常抛 McpServerUnavailableError，工具错误抛 McpToolError
    async def call_tool(self, name: str, arguments: dict[str, Any]) -> str:
        # 发出调用工具，name表示具体工具名，arguments表示传入的参数，返回值为工具执行结果的文本内容
        response = await self._call("tools/call", {"name": name, "arguments": arguments})
        parts: list[str] = []
        for item in response.get("content", []):
            if item.get("type") == "text":
                parts.append(str(item["text"]))
        return "\n".join(parts)
```

回到app.py中，我们看看做好的这个McpTool该怎么去调用
```
# 将MCP服务管理器加入到AgentRunner创建的工厂函数中
        self._sessions = SessionManager(
            store,
            runner_factory=lambda: AgentRunner(
                self._config,  # type: ignore[arg-type]
                bus=self._bus,
                trace=self._trace,
                permission_manager=self._permission_manager,
                mcp_manager=self._mcp_manager,
            ),
            bus=self._bus,
            provider=compact_provider,
        )
```

这里说明我们是在AgentRunner中加入了新参数mcp_manager，作为其工厂函数的一个参数（因为sessionmanager是用工厂函数的方法来生成它的）
那我们回到这趟旅途的最终地点，回到最开始的runner.py吧
![](vx_images/489684051569557.png)

我们提供mcp_manager中的get_tool
```
mcp/server.py
# 返回已发现的 MCP 工具列表（用于 runner 每次 run 时注入新 registry）
    def get_tools(self) -> list[McpTool]:
        return list(self._tools) #其中tools是在start_all方法中发现的所有工具列表,list()是为了返回一个新的列表副本，避免外部修改原始工具列表
```
返回所有的工具列表
然后把打包好的工具按照_ok流程注册到工具注册表中，就像标题所说的，像调用内部工具一样调用McpTool吧

## 来测试吧
对于MCP有一点可惜的是，作者虽然使用了TCP连接的方式，不过目前大部分远程MCP都其实在使用HTTP连接，所以这些处理留给各位实现吧，试着做一下有趣的验证方式，我们来连接github吧
在你的项目终端这样做
```
mkdir -p .kama/bin/github-mcp-server

curl -fL \
  https://github.com/github/github-mcp-server/releases/download/v2.3.0/github-mcp-server_Linux_x86_64.tar.gz \
  -o /tmp/github-mcp-server.tar.gz

tar -xzf /tmp/github-mcp-server.tar.gz \
  -C .kama/bin/github-mcp-server

.kama/bin/github-mcp-server/github-mcp-server --help
```
验证通过后打开网站`[personal-access-tokens](https://github.com/settings/personal-access-tokens)`
![](vx_images/253968512738177.png)
填写好获取token之后，转到项目的.env文件中，追加填入GITHUB_PERSONAL_ACCESS_TOKEN=你的令牌
然后在.kama/config.toml追加
```
[[mcp.servers]]
name = "github"
transport = "stdio"
command = "/home/coloop/ProjectSpace/Claude/.kama/bin/github-mcp-server/github-mcp-server"
args = ["stdio"]
```

然后重启终端，然后我们来试试效果？
![](vx_images/232416770929162.png)

![](vx_images/380225915949019.png)

## 流程图
最后来完成上面三个部分的流程图吧
skill流程：
![skill流程](vx_images/510541688721738.png)

subagent流程：
![subagent流程](vx_images/186197588085392.png)

MCP流程：
![MCP流程](vx_images/191442769157217.png)

## 故事结尾
居然真的做完了，这应该是我做过最大的项目了，作为智能体时代大家总是在焦虑，ai是否会替代自己，智能体到底是什么，带着这些疑惑开始了这个项目，一开始进行地很艰难，很多Python语法和项目架构让人迷惑，中途也因为各种问题暂时停止了，这是一个接近一万行代码的项目，要看懂和实现它绝非易事，感谢你能一直坚持到这里，简直像是在攀爬高山，连我自己都告诉我不可能完成的，花费这么多时间是否真的有价值呢？在ai时代学习与实现的差距被拉得很大，各位可能用几块钱就能做出一个比这个项目还要好的智能体，我们真的有必要学习吗？我不知道，但我确实做完了，对每一个阶段我都做好了对应的注释与笔记，这是我能完成的所有了，未来会变成什么样呢？编也编不完的故事，不得不踏上一条无法返回的道路，直面冰冷残酷的宇宙，谢谢你，致上谢意！
2026-12-03 coloop





