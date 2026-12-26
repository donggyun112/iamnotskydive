"""Bounded visual context for the archived single-inference JSON engine."""
from temporal import ActionWindow


class QwenFrames(ActionWindow):
    previous = None

    def attach(self, user, latest, started, pending):
        start = self.start
        intermediate = self.take(latest)
        if pending and start is not None:
            self.begin(max(start, latest.at))
        frames = []
        if self.previous is not None:
            frames.append(('Previous', self.previous))
        for frame in sorted(intermediate, key=lambda f: f.n):
            if self.previous is None or (frame.n > self.previous.n and frame.pic != self.previous.pic):
                frames.append(('Intermediate', frame))
        self.previous = latest
        parts = user['content']
        current = parts[1]
        assert current['type'] == 'image_url'
        context = []
        for role, frame in frames + [('Current', latest)]:
            ms = round((frame.at - started) * 1000)
            context.append(dict(type='text', text=f'{role} frame={frame.n} capture_ms={ms}'))
            context.append(current if frame is latest else dict(
                type='image_url', image_url=dict(url='data:image/jpeg;base64,' + frame.pic)))
        parts[1:2] = context
        return [frame.n for _, frame in frames] + [latest.n]
