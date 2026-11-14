package io.temporal.cockpit;

import java.util.List;

/** What one Industry gives the Worker: its Workflow implementation types and its Activities. */
public record Industry(String id, List<Class<?>> workflows, List<Object> activities) {
}
