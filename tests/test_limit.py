from eats.limit import Limiter


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_burst_then_refill():
    clock = Clock()
    lim = Limiter(every=20, burst=3, clock=clock)
    assert [lim.allow("a") for _ in range(4)] == [True, True, True, False]
    assert lim.allow("b")  # another visitor has their own bucket
    clock.now += 19
    assert not lim.allow("a")
    clock.now += 2
    assert lim.allow("a")
    assert not lim.allow("a")
