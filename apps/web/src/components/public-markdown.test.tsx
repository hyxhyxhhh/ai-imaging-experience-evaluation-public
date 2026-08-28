import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'

import { PublicMarkdown } from './public-markdown'

test('renders the controlled Markdown hierarchy without interpreting HTML', () => {
  const { container } = render(<PublicMarkdown markdown={`## 结论
当前结果为 **100/100**。
## 事实依据
- 系统事实：来自 \`AG23.v1\`
## 适用边界
> 基础档位，不是最终分数。
<img src=x onerror=alert(1)>`} />)
  expect(screen.getByRole('heading', { name: '结论' })).toBeInTheDocument()
  expect(screen.getByText('100/100')).toBeInTheDocument()
  expect(screen.getByText('AG23.v1')).toBeInTheDocument()
  expect(screen.getByText('基础档位，不是最终分数。')).toBeInTheDocument()
  expect(screen.getByText('<img src=x onerror=alert(1)>')).toBeInTheDocument()
  expect(container.querySelector('img')).toBeNull()
})
