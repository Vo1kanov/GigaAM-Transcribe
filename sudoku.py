"""Sudoku generation and rules, independent of the desktop interface."""
import random

DIGITS = range(1, 10)
ALL = sum(1 << d for d in DIGITS)
ROW = [i // 9 for i in range(81)]
COL = [i % 9 for i in range(81)]
BOX = [r // 3 * 3 + c // 3 for r, c in zip(ROW, COL)]
PEERS = [{j for j in range(81) if j != i and
          (ROW[j] == ROW[i] or COL[j] == COL[i] or BOX[j] == BOX[i])}
         for i in range(81)]


def unique(values, budget=2200):
    """Prove uniqueness by searching for two solutions within the budget."""
    rows, cols, boxes = ([0] * 9 for _ in range(3))
    empty = []
    for i, d in enumerate(values):
        if not d:
            empty.append(i)
            continue
        bit = 1 << d
        rows[ROW[i]] |= bit
        cols[COL[i]] |= bit
        boxes[BOX[i]] |= bit

    def search(depth):
        nonlocal budget
        if depth == len(empty):
            return 1
        budget -= 1
        if budget < 0:
            return 2
        best_count = 10
        for j in range(depth, len(empty)):
            i = empty[j]
            mask = ALL & ~(rows[ROW[i]] | cols[COL[i]] | boxes[BOX[i]])
            count = mask.bit_count()
            if count < best_count:
                best, digits, best_count = j, mask, count
                if count <= 1:
                    break
        if not digits:
            return 0
        empty[depth], empty[best] = empty[best], empty[depth]
        i = empty[depth]
        r, c, b = ROW[i], COL[i], BOX[i]
        found = 0
        while digits and found < 2:
            bit = digits & -digits
            digits ^= bit
            rows[r] ^= bit
            cols[c] ^= bit
            boxes[b] ^= bit
            found += search(depth + 1)
            rows[r] ^= bit
            cols[c] ^= bit
            boxes[b] ^= bit
        empty[depth], empty[best] = empty[best], empty[depth]
        return found

    return search(0) == 1


def generate(rng=None):
    rng = rng or random.Random()
    def grouped_order():
        return [3 * band + line for band in rng.sample(range(3), 3)
                for line in rng.sample(range(3), 3)]
    rows, cols = grouped_order(), grouped_order()
    digits = rng.sample(list(DIGITS), 9)
    solution = [digits[(3 * r + r // 3 + c) % 9] for r in rows for c in cols]
    if rng.choice((True, False)):
        solution = [solution[c * 9 + r] for r in range(9) for c in range(9)]
    givens = solution.copy()
    for i in rng.sample(range(81), 81):
        givens[i] = 0
        if not unique(givens):
            givens[i] = solution[i]
        if givens.count(0) == 49:
            break
    return solution, givens


class Round:
    def __init__(self):
        self.solution, self.givens = generate()
        self.values = self.givens.copy()
        self.notes = [set() for _ in range(81)]
        self.lives = 3
        self.finished = False

    def enter(self, i, digit, pencil=False):
        if self.finished or self.values[i] or digit not in DIGITS:
            return 'ignored'
        if pencil:
            self.notes[i].symmetric_difference_update({digit})
            return 'note'
        if self.solution[i] != digit:
            self.lives -= 1
            self.finished = self.lives == 0
            return 'wrong'
        self.values[i] = digit
        self.notes[i].clear()
        for j in PEERS[i]:
            self.notes[j].discard(digit)
        self.finished = all(self.values)
        return 'correct'
