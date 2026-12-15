let sequence = 0
let stack: number[] = []

export function pushModal(): number {
  const id = ++sequence
  stack.push(id)
  return id
}

export function popModal(id: number): void {
  stack = stack.filter((item) => item !== id)
}

export function isTopModal(id: number): boolean {
  return stack[stack.length - 1] === id
}

export function modalStackSize(): number {
  return stack.length
}
