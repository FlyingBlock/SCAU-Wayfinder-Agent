# seed/ — 栏目种子白名单与官方通知列表存档

- `scau_bio_seed.yaml`：离线批量采集的入口清单（分组、栏目名、列表页 URL、站点、主题、优先级）。抓取只会访问这里列出的栏目（以及正文里的附件链接）。
- `scau_notice_lists.json`：华南农业大学 55 个官方活动/竞赛/教务/学工/科研/就业及全校各学院通知发布列表页网址存档（含备用 URL、分页规律与「可搜内容」说明），供首页 Agent 在**无本地语料或需要最新通知**时按主题/学院精准定位并实时浏览。

## 结构

```yaml
groups:
  - id: life
    name: 生命科学学院
    sites:
      - name: 通知公告
        url: https://life.scau.edu.cn/tzgg/list.htm
        site: life.scau.edu.cn
        topic: academic
        priority: 1
        status: ok
```

## 范围

`python -m wayfinder crawl --scope ...`：

| scope | 含义 |
|---|---|
| `narrow` | 42 个高信号栏目（推荐起步） |
| `p1` | 165 个 P1 栏目 |
| `p2` | 218 个栏目 |
| `all` | 种子全量 |

`crawl --url <列表页>` 可临时只抓一个栏目，调试用。

## 新增栏目

1. 在对应分组下加一条（`url` 必须是列表页，不是正文页）；
2. `python -m wayfinder doctor` 会检查种子数量与 `narrow` 命中；
3. 先用 `crawl --url ... --max-pages 2` 验证解析是否正常。
