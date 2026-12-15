"""Shared tile swaps for the collaboration puzzle."""
from collections import Counter


def swap_plan(current,target):
    if Counter(current)!=Counter(target):raise ValueError('piece inventory mismatch')
    work=list(current);moves=[]
    for i,wanted in enumerate(target):
        if work[i]==wanted:continue
        j=next(j for j in range(i+1,len(work)) if work[j]==wanted)
        moves.append((j,i));work[i],work[j]=work[j],work[i]
    return moves
