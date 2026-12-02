import { integer, real, sqliteTable, text } from 'drizzle-orm/sqlite-core';
export const tracks = sqliteTable('tracks', {
 id: text('id').primaryKey(), lot: text('lot').notNull(), name: text('name').notNull(), notes: text('notes').notNull().default(''),
 baseCamp: text('base_camp',{mode:'json'}).$type<{x:number;y:number}[]>(),
 gates: text('gates').notNull(), closed: integer('closed').notNull().default(0), scale: real('scale').notNull(),
 eventMode: text('event_mode').notNull().default('free'), straightEnds: text('straight_ends').notNull().default('wide'),
 createdAt: text('created_at').notNull(), updatedAt: text('updated_at').notNull(), revision: integer('revision').notNull().default(1)
});
