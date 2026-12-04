## Description:

帮助 Ozon 和 Ozon Global 卖家通过 LinkPix/qhkit 生成白底主图、俄文卖点图、详情长图和活动海报，并在提交前查询可用模型、报价和任务参数。

This skill is ready for commercial/non-commercial use.

## Publisher:

[autoagc](https://clawhub.ai/user/autoagc)

### License/Terms of Use:

MIT-0

## Use Case:

External sellers and ecommerce operators use this skill to guide an agent through Ozon-specific product image, carousel, detail-page, and campaign-image generation. It helps collect required inputs, call qhkit option and estimate commands, confirm chargeable submissions, and return generated image results.

### Deployment Geography for Use:

Global

## Known Risks and Mitigations:

Risk: The skill may install or upgrade unpinned external packages and run qhkit commands.

Mitigation: Preinstall reviewed, pinned versions of @iqinghu/qhkit and related dependencies before enabling the skill.

Risk: The skill workflow can involve API token setup through an agent conversation.

Mitigation: Configure tokens through a secure local secret store or environment variable instead of sending secrets in chat.

Risk: Global installs, @latest upgrades, and shell startup changes can alter the user's environment.

Mitigation: Review and approve environment changes explicitly, and avoid automatic global installs, @latest upgrades, or shell startup edits.

## Reference(s):

- [ClawHub skill page](https://clawhub.ai/autoagc/skills/linkpix-ozon-image)
- [@iqinghu/qhkit npm package](https://www.npmjs.com/package/@iqinghu/qhkit)
- [Qinghu API key dashboard](https://www.iqinghu.com/workbench/dashboard/api-keys)
- [Qinghu API key guide](https://xcnzsfe4uxrw.feishu.cn/wiki/KJ0Ywsyw8iAXmRkz5l4cddDbn6g)

## Skill Output:

**Output Type(s):** [text, markdown, shell commands, configuration, guidance]

**Output Format:** [Markdown with inline shell commands and JSON command parameters]

**Output Parameters:** [1D]

**Other Properties Related to Output:** [May return generated image URLs and qhkit JSON status or billing details when the agent runs the referenced commands.]

## Skill Version(s):

0.1.1 (source: server evidence release.version)

## Ethical Considerations:

Users should evaluate whether this skill is appropriate for their environment, review any generated or modified files before relying on them, and apply their organization's safety, security, and compliance requirements before deployment.
