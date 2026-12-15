# AI代码生成视频

这个代码仓库最初目的是，看一看 AI 能不能写代码得到视频，以及如果可以，稍微比较一下不同模型效果的差异。

模型及 AI 编程工具：MiniMax-M4 + DeepSeek Harness。模型用官网 API。

AGENTS.md 以及有关技能，来自另一个代码仓库 [xor-agent](https://github.com/qp91mn64/xor-agent)，有删改。

## Ex1 矩阵乘法演示视频

包括定义、怎么计算、基本性质、与向量的关系。AI 提问之后就开工了，故没有徒手检查就拿到了产出的视频。提交前没让 AI 再改视频。

结果：能画，深色背景，没声音，文字看起来有点奇怪，比如第 4 小节“与向量”像没写完。

难道 MiniMax-M4 模型的能力没发挥出来？怀疑现有的 AGENTS.md 不太适合这个模型，待调整。此外计划后续实验换流程，用子智能体。

DeepSeek Harness 版本 V0.2.2-rc.3。

## 有关仓库

[code-to-video-study-2](https://github.com/qp91mn64/code-to-video-study-2)：个人代码仓库，也是用 AI 写代码产出视频，主要区别是用 DeepSeek-V4.1-Flash-1214 模型。

## 许可

除非另有说明，整个仓库统一用 MIT 许可证，包括源码、文档、视频、有关技能等。
